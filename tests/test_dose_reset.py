"""Demo reset: transactional fake connections, no live DB, robot or messaging."""

import asyncio
import copy
import inspect
import logging
import re
import sys
import types
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

stub = types.ModuleType("asyncpg")
stub.Pool = object
sys.modules.setdefault("asyncpg", stub)

from app import config
from app.dependencies import get_consented_user, get_current_user
from app.jobs import missed_dose_job
from app.routers import api_device, api_reachy
from app.services import consent_service, dose_reset, outbox, reachy_tasks
from app.services.intake_detection import IntakeDetectionService
from app.services.line_service import LineService
from app.services.monitor_service import registry
from app.services import dose_state
import dose_facts

NOW = datetime(2026, 11, 24, 4, 5, tzinfo=timezone.utc)  # Nov 24, 12:05 Taipei
OPEN = ("queued", "leased", "searching", "in_progress")
# DOSES_SQL is built at import, before env enables demo mode for reset authorization.
# Capture the shared builder under that same configuration, including demo exclusions.
MEAL_RETRY_WAITING_SQL = reachy_tasks.meal_retry_waiting_sql("i")


def dose(i, status, *, when=NOW, owner=7, active=True, units=None):
    return dict(intk_id=i, med_id=10, u_id=owner, is_active=active, intake_stats=status,
                intake_time_stamp=when, units_taken=units, actual_intake_time=NOW,
                detection_confidence=.9, detection_method="manual", emot_id=5,
                taken_notified=True, reminder_sent=False, missed_reminders_sent=2,
                notify_stats="pending", notify_time=None, remind_after_minutes=10,
                remind_after_retries=3, meal_retry_waiting=False)


class Connection:
    def __init__(self):
        self.doses = [dose(1, "taken", units=Decimal("0.5")), dose(2, "pending_confirmation"),
                      dose(3, "missed"), dose(4, "skipped"), dose(5, "pending", when=NOW + timedelta(hours=8))]
        self.confirmations = [dict(confirmation_id="request", intk_ids=[2], u_id=7, resolution=None)]
        self.tasks = []
        self.events = [dict(intk_id=1, u_id=7, outcome="taken")]
        self.stock = Decimal("10")
        self.calls = []
        self.in_transaction = False
        self.commits = self.rollbacks = 0
        self.fail_update = False

    @asynccontextmanager
    async def transaction(self):
        saved = copy.deepcopy((self.doses, self.confirmations, self.events, self.stock))
        self.in_transaction = True
        try:
            yield
        except Exception:
            self.doses, self.confirmations, self.events, self.stock = saved
            self.rollbacks += 1
            raise
        else:
            self.commits += 1
        finally:
            self.in_transaction = False

    def selected(self, args):
        owner, start, end = args
        assert start.isoformat() == "2026-11-24T00:00:00+08:00"
        assert end - start == timedelta(days=1)
        return [r for r in self.doses if r["u_id"] == owner and r["is_active"]
                and start <= r["intake_time_stamp"] < end and r["intake_stats"] in dose_reset.STATUSES]

    async def fetch(self, sql, *args):
        self.calls.append((sql, args))
        if sql.startswith("UPDATE intake SET intake_stats"):
            assert self.in_transaction
            assert not any(name in sql for name in ("notify_stats", "reminder_sent", "missed_reminders_sent"))
            assert ", WHERE" not in sql
            if self.fail_update:
                raise RuntimeError("failed write")
            return dose_facts.move(sql, args, {r["intk_id"]: r for r in self.doses})
        if sql == dose_reset.TASKS_SQL:
            assert self.in_transaction and "cardinality(intk_ids) > 0" in sql and "FOR UPDATE" in sql
            return [r for r in self.tasks if r["u_id"] == args[0] and r["status"] in OPEN and r["intk_ids"]]
        if sql == dose_reset.CONFIRMATIONS_SQL:
            ids = {r["intk_id"] for r in self.selected(args)}
            return [r.copy() for r in self.confirmations if r["u_id"] == args[0]
                    and r["resolution"] is None and ids.intersection(r["intk_ids"])]
        if sql == dose_reset.DOSES_SQL:
            assert "FOR UPDATE OF i, m NOWAIT" in sql
            assert "m.is_active = TRUE" in sql and "m.u_id = $1" in sql
            assert "i.intake_stats IN ('taken','pending_confirmation','skipped','missed')" in sql
            assert "LEFT JOIN notification_settings ns ON ns.u_id = i.u_id" in sql
            assert "COALESCE(ns.remind_after_minutes, 10)" in sql
            assert "COALESCE(ns.remind_after_retries, 3)" in sql
            assert f"{MEAL_RETRY_WAITING_SQL} AS meal_retry_waiting" in sql
            return [r.copy() for r in self.selected(args)]
        if sql.startswith("SELECT e.event_id") or sql.startswith("SELECT med_id FROM medication"):
            assert "FOR UPDATE" in sql
            return []
        raise AssertionError(sql)

    async def fetchrow(self, sql, *args):
        assert "FROM reachy_device" in sql
        return None

    async def execute(self, sql, *args):
        self.calls.append((sql, args))
        assert self.in_transaction
        if sql.startswith("LOCK TABLE"):
            assert "NOWAIT" in sql
        elif sql.startswith("UPDATE medication"):
            assert args[:2] == (7, 10)
            self.stock += Decimal(1) if args[2] is None else args[2]
        elif sql.startswith("UPDATE dose_confirmation"):
            row = next(r for r in self.confirmations if r["confirmation_id"] == args[0])
            row.update(resolution=args[1], resolved_at=args[3], resolved_by=args[2])
        elif sql.startswith("UPDATE notification_outbox SET status='cancelled'"):
            assert any(r["confirmation_id"] == args[0] for r in self.confirmations)
            assert "last_error='confirmation_closed'" in sql
        elif sql.startswith("UPDATE monitor_event"):
            for row in self.events:
                if row["u_id"] == args[0] and row["intk_id"] in args[1] and row["outcome"] == "taken":
                    row.update(outcome="rejected", corrected_at=args[2])
        else:
            raise AssertionError(sql)  # No new notifications or supply writes are allowed.


class Pool:
    def __init__(self, conn):
        self.conn = conn

    @asynccontextmanager
    async def acquire(self):
        yield self.conn


@pytest.fixture
def env(monkeypatch):
    conn = Connection()
    monkeypatch.setattr(config, "REACHY_DEMO_MODE", True)
    monkeypatch.setattr(config, "MEDCARE_TIMEZONE", "Asia/Taipei")
    monkeypatch.setattr(dose_reset, "get_pool", lambda: Pool(conn))
    monkeypatch.setattr(dose_reset.schedule, "current_time", lambda: NOW)
    monkeypatch.setattr(registry, "sessions", {})
    monkeypatch.setattr(IntakeDetectionService, "_instance", None)
    monkeypatch.setattr(api_device, "_live_chats", {})

    def forbidden(*args, **kwargs):
        pytest.fail("Reset must not send messages, start a robot or enqueue notifications")

    for name in ("enqueue", "enqueue_to_contacts", "wake"):
        monkeypatch.setattr(outbox, name, forbidden)
    for name in ("send_text", "push_messages", "send_missed_dose_alert"):
        monkeypatch.setattr(LineService, name, forbidden)
    monkeypatch.setattr(api_reachy.reachy_tasks, "enqueue_reachy_task", forbidden)
    return conn


def reset():
    return asyncio.run(dose_reset.reset_today(7))


def test_demo_off_refused_before_any_database_work(env, monkeypatch):
    monkeypatch.setattr(config, "REACHY_DEMO_MODE", False)
    with pytest.raises(HTTPException) as err:
        reset()
    assert (err.value.status_code, err.value.detail) == (404, "demo_mode_disabled")
    assert not env.calls


def test_reset_outcomes_stock_confirmations_and_evidence_without_messages(env, caplog):
    future = copy.deepcopy(env.doses[-1])
    with caplog.at_level(logging.INFO, logger=dose_reset.__name__):
        result = reset()
    assert result == {"reset": 4, "by_status": {"taken": 1, "pending_confirmation": 1, "missed": 1, "skipped": 1},
                      "confirmations_closed": 1, "skipped_past_window": 0}
    assert env.commits == 1 and env.stock == Decimal("10.5")
    assert env.doses[-1] == future
    for row in env.doses[:4]:
        assert row["intake_stats"] == "pending"
        for field in ("actual_intake_time", "units_taken", "detection_confidence", "detection_method", "emot_id"):
            assert row[field] is None
        assert row["taken_notified"] is False
        assert row["reminder_sent"] is False and row["notify_stats"] == "pending"
        assert row["missed_reminders_sent"] == 2 and row["notify_time"] is None
    assert env.confirmations[0]["resolution"] == "expired"
    assert env.confirmations[0]["resolved_by"] is None
    assert env.events[0]["outcome"] == "rejected"
    assert len(caplog.records) == 1 and "reset=4" in caplog.text
    assert not any("INSERT INTO notification" in sql or "medication_supply" in sql for sql, _ in env.calls)


@pytest.mark.parametrize("units,expected", [(None, "11"), (Decimal(0), "10"), (Decimal("2.5"), "12.5")])
def test_stock_uses_original_units_including_zero_and_legacy_null(env, units, expected):
    env.doses[0]["units_taken"] = units
    reset()
    assert env.stock == Decimal(expected)


def test_own_local_day_active_medicines_only(env):
    untouched = [dose(20, "taken", when=NOW.replace(hour=15) - timedelta(days=1)),
                 dose(21, "taken", when=NOW + timedelta(days=1)),
                 dose(22, "taken", owner=8), dose(23, "taken", active=False)]
    before = copy.deepcopy(untouched)
    env.doses.extend(untouched)
    reset()
    assert env.doses[-4:] == before


def test_second_reset_does_not_restore_stock_twice(env):
    reset()
    assert reset() == {"reset": 0, "by_status": {}, "confirmations_closed": 0, "skipped_past_window": 0}
    assert env.stock == Decimal("10.5")


@pytest.mark.parametrize("status", dose_reset.STATUSES)
def test_past_window_rows_and_their_evidence_are_untouched_and_counted(env, status):
    old = dose(20, status, when=NOW - timedelta(minutes=31), units=Decimal("2"))
    old.update(reminder_sent=True, notify_stats="sent", missed_reminders_sent=3)
    event = dict(intk_id=20, u_id=7, outcome="taken")
    confirmation = dict(confirmation_id="old", intk_ids=[20], u_id=7, resolution=None)
    before = copy.deepcopy((old, event, confirmation))
    env.doses.append(old)
    env.events.append(event)
    env.confirmations.append(confirmation)
    result = reset()
    assert result["reset"] == 4 and result["skipped_past_window"] == 1
    assert result["confirmations_closed"] == 1
    assert (old, event, confirmation) == before
    assert env.stock == Decimal("10.5")


@pytest.mark.parametrize("minutes,retries,when,expected", [
    (10, 3, NOW - timedelta(minutes=25), 1),  # five minutes before the deadline
    (10, 3, NOW - timedelta(minutes=30), 0),  # exactly at the final alert
    (10, 3, NOW - timedelta(minutes=30) + timedelta(seconds=1), 0),  # ad-hoc uses bucket
    (10, 3, NOW - timedelta(minutes=29), 0),  # whole-minute time also buckets down
    (10, 3, NOW - timedelta(minutes=24, seconds=59), 1),  # in-window ad-hoc
    (7, 2, NOW - timedelta(minutes=10), 1),  # user's 14-minute window
    (7, 2, NOW - timedelta(minutes=15), 0),
    (20, 4, NOW - timedelta(minutes=60), 1),  # user's extended window
    (10, 0, NOW, 1),  # job's outer time_since_slot > 0 guard
    (10, 0, NOW - timedelta(seconds=1), 0),
    (0, 3, NOW - timedelta(seconds=1), 0),
    (10, 0, NOW + timedelta(seconds=1), 1),  # later today, even within this bucket
    (10, 3, NOW + timedelta(hours=8), 1),
])
def test_deadline_uses_job_bucket_and_user_settings(env, minutes, retries, when, expected):
    env.doses = [dose(1, "taken", when=when)]
    env.doses[0].update(remind_after_minutes=minutes, remind_after_retries=retries)
    env.confirmations = []
    before = copy.deepcopy(env.doses)
    result = reset()
    assert result["reset"] == expected
    assert result["skipped_past_window"] == 1 - expected
    if not expected:
        assert env.doses == before and env.stock == 10


def test_meal_hold_matches_job_until_released():
    row = dose(1, "taken", when=NOW - timedelta(hours=1))
    assert dose_reset._past_window(row, NOW)
    row["meal_retry_waiting"] = True
    assert not dose_reset._past_window(row, NOW)
    # In a real reset, an open meal-retry task is caught by the existing busy
    # refusal before row selection; releasing the hold restores the deadline.
    row["meal_retry_waiting"] = False
    assert dose_reset._past_window(row, NOW)


@pytest.mark.parametrize("sent,retries,notify", [(True, 3, "sent"), (True, 1, "pending"), (False, 0, None)])
def test_reset_preserves_reminder_history_and_never_writes_notify_stats(env, sent, retries, notify):
    for row in env.doses[:4]:
        row.update(reminder_sent=sent, missed_reminders_sent=retries, notify_stats=notify, notify_time=NOW)
    assert reset()["reset"] == 4
    for row in env.doses[:4]:
        assert row["reminder_sent"] is sent
        assert row["missed_reminders_sent"] == retries
        assert row["notify_stats"] == notify and row["notify_time"] == NOW
    writes = [sql for sql, _ in env.calls if sql.startswith("UPDATE intake")]
    assert writes and all("notify_stats" not in sql for sql in writes)


def test_confirmation_spanning_expired_and_eligible_doses_refuses_atomically(env):
    env.doses.append(dose(20, "pending_confirmation", when=NOW - timedelta(hours=1)))
    env.confirmations[0]["intk_ids"].append(20)
    before = copy.deepcopy((env.doses, env.confirmations, env.events, env.stock))
    with pytest.raises(HTTPException) as err:
        reset()
    assert (err.value.status_code, err.value.detail) == (409, "confirmation_spans_other_doses")
    assert (env.doses, env.confirmations, env.events, env.stock) == before


@pytest.mark.parametrize("status", OPEN)
def test_running_dose_task_refuses_without_changes(env, status):
    env.tasks = [dict(u_id=7, status=status, intk_ids=[1])]
    before = copy.deepcopy(env.doses)
    with pytest.raises(HTTPException) as err:
        reset()
    assert (err.value.status_code, err.value.detail) == (409, "dose_task_running")
    assert env.doses == before and env.stock == 10 and env.rollbacks == 1


def test_checkin_only_and_other_patient_tasks_do_not_block(env):
    env.tasks = [dict(u_id=7, status="in_progress", intk_ids=[]), dict(u_id=8, status="queued", intk_ids=[99])]
    registry.sessions["chat"] = SimpleNamespace(u_id=7, ended=False, intk_id=None,
                                               started_mode="observe", detector_session_id="observe")
    assert reset()["reset"] == 4


def test_monitor_blocks_even_after_record_switches_to_observe(env):
    registry.sessions["dose"] = SimpleNamespace(u_id=7, ended=False, intk_id=1, started_mode="dose")
    with pytest.raises(HTTPException) as err:
        reset()
    assert err.value.detail == "monitor_in_progress" and not env.calls


def test_live_medicine_step_blocks(env):
    api_device._live_chats[7] = SimpleNamespace(medicine_busy=lambda: True)
    with pytest.raises(HTTPException) as err:
        reset()
    assert err.value.detail == "medicine_in_progress" and not env.calls


def test_active_intake_detector_blocks(env, monkeypatch):
    state = SimpleNamespace(user_id=7, ended=False, session_id="old", borrowers=0, last_active=100)
    monkeypatch.setattr(IntakeDetectionService, "_instance", SimpleNamespace(_clock=lambda: 101, _sessions={"old": state}))
    with pytest.raises(HTTPException) as err:
        reset()
    assert err.value.detail == "monitor_in_progress"


def test_shared_confirmation_outside_scope_refuses_atomically(env):
    env.confirmations[0]["intk_ids"].append(99)
    with pytest.raises(HTTPException) as err:
        reset()
    assert err.value.detail == "confirmation_spans_other_doses"
    assert env.stock == 10 and env.confirmations[0]["resolution"] is None


def test_failure_rolls_back_stock_confirmation_and_evidence(env):
    before = copy.deepcopy((env.doses, env.confirmations, env.events, env.stock))
    env.fail_update = True
    with pytest.raises(RuntimeError, match="failed write"):
        reset()
    assert (env.doses, env.confirmations, env.events, env.stock) == before
    assert env.rollbacks == 1


def test_lock_conflict_is_clear_409(env, monkeypatch):
    class Busy(Exception):
        sqlstate = "55P03"

    async def locked(*args):
        raise Busy()

    monkeypatch.setattr(env, "execute", locked)
    with pytest.raises(HTTPException) as err:
        reset()
    assert (err.value.status_code, err.value.detail) == (409, "dose_reset_busy")


def test_dismissed_notifications_are_not_filtered_by_missed_job():
    # Dismiss sets notify_stats='sent' even for pending doses. Neither the initial
    # SELECT nor final missed UPDATE may filter it out of reminders/family alerts.
    source = inspect.getsource(missed_dose_job.check_missed_doses)
    assert not re.search(r"(?:\w+\.)?notify_stats\s+(?:IS|IN|NOT|=|!|<|>)", source.replace("notify_stats = 'sent'", ""), re.I)
    assert source.count("notify_stats") == 0
    assert 'dose_state.move(conn, u_id, due_ids, "missed"' in source
    assert dose_state.MOVES["missed"][2] == "notify_stats = 'sent'"
    assert "notify_stats" not in inspect.getsource(dose_state.move)


def test_endpoint_uses_authenticated_owner_and_consent(env, monkeypatch):
    app = FastAPI()
    app.include_router(api_reachy.router)
    app.dependency_overrides[get_current_user] = lambda: {"u_id": 7}
    state = {}

    async def consent(*args):
        return state

    monkeypatch.setattr(consent_service, "get_state", consent)
    client = TestClient(app)
    response = client.post("/api/reachy/demo/reset-today", json={"u_id": 8})
    assert response.status_code == 403 and response.json()["detail"] == "consent_required"
    assert not env.calls
    state["core"] = {"granted": True, "terms_version": config.TERMS_VERSION}
    response = client.post("/api/reachy/demo/reset-today", json={"u_id": 8})
    assert response.status_code == 200 and response.json()["reset"] == 4
    assert response.json()["skipped_past_window"] == 0
    route = next(r for r in app.routes if r.path == "/api/reachy/demo/reset-today")
    assert get_consented_user in {d.call for d in route.dependant.dependencies}


@pytest.mark.parametrize("enabled", [False, True])
def test_status_exposes_demo_mode_even_without_pairing(env, monkeypatch, enabled):
    monkeypatch.setattr(config, "REACHY_DEMO_MODE", enabled)
    assert asyncio.run(api_reachy._status(env, 7)) == {"paired": False, "demo_mode": enabled}
