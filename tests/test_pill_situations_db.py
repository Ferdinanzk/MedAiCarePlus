"""Pill-taking situations that went wrong when played through on 5 Dec 2026, against a real PostgreSQL (opt-in:
RUN_DEMO_DB_TESTS=1 and DATABASE_URL of a throwaway database with sql/init.sql loaded; never the live one)."""

import asyncio
import json
import os
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, Mock

import pytest

from app import config
from app.services import (consent_service, demo_medicine, dose_confirmation, dose_safety, reachy_tasks,
                          voice_lines)

pytestmark = pytest.mark.skipif(os.getenv("RUN_DEMO_DB_TESTS") != "1", reason="isolated PostgreSQL check is opt-in")


class Pool:
    def __init__(self, conn):
        self.conn = conn

    @asynccontextmanager
    async def acquire(self):
        yield self.conn


class Home:
    """One patient with a robot and one medicine; everything is rolled back."""

    def __init__(self, conn, u_id, med_id, device):
        self.conn, self.u_id, self.med_id, self.device = conn, u_id, med_id, device
        self.now = datetime.now(timezone.utc)

    async def dose(self, ago=timedelta(minutes=5), stats="pending"):
        return await self.conn.fetchval(
            "INSERT INTO intake (u_id, med_id, intake_time_stamp, intake_stats) VALUES ($1, $2, $3, $4) "
            "RETURNING intk_id", self.u_id, self.med_id, self.now - ago, stats)

    async def asked_family(self, dose, ago, resolution=None, resolved_after=None):
        return await self.conn.fetchval(
            "INSERT INTO dose_confirmation (confirmation_id, u_id, intk_ids, previous_status, source, created_at, "
            "resolution, resolved_at) VALUES ($1, $2, $3, $4::jsonb, 'patient_claim', $5, $6, $7) "
            "RETURNING confirmation_id", uuid.uuid4(), self.u_id, [dose], json.dumps({str(dose): "pending"}),
            self.now - ago, resolution, self.now - ago + resolved_after if resolved_after is not None else None)

    async def visit(self, dose, status, detail=None, lease=timedelta(minutes=1), not_before=None):
        return await self.conn.fetchval(
            "INSERT INTO reachy_task (task_id, u_id, slot_time, intk_ids, reason, status, expires_at, lease_owner, "
            "lease_until, detail, not_before) VALUES ($1, $2, $3, $4, 'upcoming', $5, $6, $7, $8, $9::jsonb, $10) "
            "RETURNING task_id", uuid.uuid4(), self.u_id, self.now - timedelta(hours=1), [dose], status,
            self.now + timedelta(hours=1), None if status in ("queued", "not_found") else self.device,
            None if status in ("queued", "not_found") else self.now + lease, json.dumps(detail or {}), not_before)

    async def queued(self):
        rows = await self.conn.fetch("SELECT * FROM reachy_task WHERE u_id = $1 AND status = 'queued'", self.u_id)
        return [(list(row["intk_ids"]), row["reason"], reachy_tasks._detail(row)) for row in rows]


@asynccontextmanager
async def home(monkeypatch):
    import asyncpg
    consent = {scope: {"granted": True, "terms_version": config.TERMS_VERSION} for scope in ("core", "robot_camera")}
    monkeypatch.setattr(consent_service, "fetch_state", AsyncMock(return_value=consent))
    monkeypatch.setattr(voice_lines, "render_ahead_for_patient", Mock())
    conn = await asyncpg.connect(os.environ["DATABASE_URL"])
    tx = conn.transaction()
    await tx.start()
    try:
        u_id = await conn.fetchval(
            'INSERT INTO "user" (name, email, face_label) VALUES ($1, $2, $3) RETURNING u_id',
            "Amy", f"{uuid.uuid4()}@example.com", str(uuid.uuid4()))
        device = uuid.uuid4()
        await conn.execute("INSERT INTO reachy_device (device_id, u_id, token_hash) VALUES ($1, $2, $3)",
                           device, u_id, uuid.uuid4().hex + uuid.uuid4().hex)
        med_id = await conn.fetchval(
            "INSERT INTO medication (u_id, med_name, schedule_time, pill_prescribed, is_active, min_interval_minutes) "
            "VALUES ($1, 'Acetal', '{}'::jsonb, 30, TRUE, 360) RETURNING med_id", u_id)
        monkeypatch.setattr(reachy_tasks, "get_pool", lambda: Pool(conn))
        yield Home(conn, u_id, med_id, device)
    finally:
        await tx.rollback()
        await conn.close()


SEARCHED = {"demo_search": {"started_at": "2026-12-05T00:00:00+00:00", "active": True, "search_seconds": 45}}


@pytest.mark.parametrize("status, clock", [("searching", True), ("in_progress", False)])
def test_the_search_clock_ends_when_the_patient_is_found(monkeypatch, status, clock):
    """A robot app restarted mid-visit took the old clock and said it could not find the patient in front of it."""
    async def scenario():
        async with home(monkeypatch) as h:
            task_id = await h.visit(await h.dose(), status, SEARCHED)
            task = await h.conn.fetchrow("SELECT * FROM reachy_task WHERE task_id = $1", task_id)
            assert ("search_elapsed_seconds" in await reachy_tasks.task_payload(h.conn, task)) is clock
    asyncio.run(scenario())


def test_a_visit_handed_out_again_after_a_wifi_drop_gets_a_new_search(monkeypatch):
    async def scenario():
        async with home(monkeypatch) as h:
            lost = await h.visit(await h.dose(), "searching", SEARCHED, lease=-timedelta(minutes=1))
            await reachy_tasks.maintenance()
            task = await h.conn.fetchrow("SELECT * FROM reachy_task WHERE task_id = $1", lost)
            assert task["status"] == "queued" and "search_elapsed_seconds" not in await reachy_tasks.task_payload(
                h.conn, task)
            await h.conn.execute("UPDATE reachy_task SET status = 'searching' WHERE task_id = $1", lost)
            task = await h.conn.fetchrow("SELECT * FROM reachy_task WHERE task_id = $1", lost)
            task = await demo_medicine.begin_search(h.conn, task)
            assert (await reachy_tasks.task_payload(h.conn, task))["search_elapsed_seconds"] < 5
    asyncio.run(scenario())


@pytest.mark.parametrize("ago", [timedelta(minutes=1), timedelta(seconds=130), timedelta(minutes=10)])
def test_familys_not_taken_after_the_asking_task_ended_brings_the_robot_back(monkeypatch, ago):
    """Task ownership, not the age of the answer, decides whether a new visit is needed."""
    async def scenario():
        async with home(monkeypatch) as h:
            dose = await h.dose(stats="pending_confirmation")
            task = await h.visit(dose, "completed")
            slot = schedule_slot(await h.conn.fetchval("SELECT intake_time_stamp FROM intake WHERE intk_id = $1", dose))
            await h.conn.execute("UPDATE reachy_task SET slot_time = $2 WHERE task_id = $1", task, slot)
            request = await h.asked_family(dose, ago)
            await h.conn.execute("UPDATE dose_confirmation SET task_id = $2 WHERE confirmation_id = $1", request, task)
            assert (await dose_confirmation.resolve(h.conn, request, None, "not_taken"))["resolution"] == "denied"
            assert await h.queued() == [([dose], "missed_retry", {"family_said_no": True})]
            assert await h.conn.fetchval("SELECT intake_stats FROM intake WHERE intk_id = $1", dose) == "pending"
    asyncio.run(scenario())


@pytest.mark.parametrize("ago", [timedelta(seconds=30), timedelta(seconds=130), timedelta(minutes=10)])
@pytest.mark.parametrize("stats", ["pending", "taken", "skipped", "pending_confirmation"])
def test_not_taken_during_the_asking_task_retries_only_doses_still_open(monkeypatch, ago, stats):
    async def scenario():
        async with home(monkeypatch) as h:
            dose = await h.dose(stats="pending_confirmation")
            slot = schedule_slot(await h.conn.fetchval("SELECT intake_time_stamp FROM intake WHERE intk_id = $1", dose))
            chat = await h.visit(dose, "in_progress")
            await h.conn.execute("UPDATE reachy_task SET slot_time = $2 WHERE task_id = $1", chat, slot)
            request = await h.asked_family(dose, ago)
            await h.conn.execute("UPDATE dose_confirmation SET task_id = $2 WHERE confirmation_id = $1", request, chat)
            await dose_confirmation.resolve(h.conn, request, None, "not_taken")
            assert await h.queued() == []
            assert await h.conn.fetchval("SELECT COUNT(*) FROM reachy_task WHERE u_id = $1", h.u_id) == 1
            held = await h.conn.fetchrow("SELECT * FROM reachy_task WHERE task_id = $1", chat)
            assert held["status"] == "in_progress"
            retry = reachy_tasks._detail(held)["retry_due"]
            assert retry["intk_ids"] == [dose] and retry["family_said_no"] is True
            assert await reachy_tasks.task_due(h.conn, h.u_id)
            # The robot may re-run the dose itself before ending the asking task.
            await h.conn.execute("UPDATE intake SET intake_stats = $2 WHERE intk_id = $1", dose, stats)
            assert await reachy_tasks.task_due(h.conn, h.u_id) is (stats == "pending")
            from app.services import family_call
            monkeypatch.setattr(family_call, "after_visit_soon", Mock())
            await reachy_tasks.set_status(h.u_id, str(h.device), str(chat), "completed", {})
            assert await h.queued() == ([([dose], "missed_retry", {"family_said_no": True})]
                                        if stats == "pending" else [])
    asyncio.run(scenario())


def schedule_slot(when):
    from app.jobs.missed_dose_job import _slot_key
    return _slot_key(when)


def test_calling_xiaoci_after_a_failed_search_still_passes_on_not_taken(monkeypatch):
    async def scenario():
        async with home(monkeypatch) as h:
            dose = await h.dose()
            await h.visit(dose, "not_found", {"demo_waiting": True, "demo_waiting_ids": [dose],
                                              "outcomes": {str(dose): "family_denied"}})
            await h.conn.execute("UPDATE reachy_task SET finished_at = NOW() WHERE u_id = $1", h.u_id)
            assert await demo_medicine.resume(h.conn, h.u_id, "wake-1")
            assert (await h.queued())[0][2]["family_said_no"] is True
    asyncio.run(scenario())


@pytest.mark.parametrize("resolution, resolved_after, refused", [
    (None, None, True),                                  # still waiting for family (as before)
    ("expired", timedelta(hours=2, minutes=1), True),    # nobody ever answered: the pill may have gone down
    ("expired", timedelta(minutes=1), False),            # a demo reset closed it
    ("denied", timedelta(minutes=5), False),             # family said it was not taken
])
def test_an_unanswered_request_still_protects_against_a_double_dose(monkeypatch, resolution, resolved_after, refused):
    async def scenario():
        async with home(monkeypatch) as h:
            first = await h.dose(timedelta(hours=3), "pending" if resolution else "pending_confirmation")
            await h.asked_family(first, timedelta(hours=2, minutes=55), resolution, resolved_after)
            second = await h.dose(timedelta(minutes=1))
            if refused:
                with pytest.raises(dose_safety.DoseTooSoon):
                    await dose_safety.check(h.conn, h.u_id, [second])
            else:
                await dose_safety.check(h.conn, h.u_id, [second])
    asyncio.run(scenario())


@pytest.mark.parametrize("status", ["pending", "missed"])
@pytest.mark.parametrize("elapsed, counts", [
    (dose_safety.MIN_ANSWER_WINDOW, True),
    (dose_safety.MIN_ANSWER_WINDOW + timedelta(minutes=1), True),
    (dose_safety.MIN_ANSWER_WINDOW - timedelta(seconds=1), False),
])
def test_unanswered_expiry_uses_up_the_daily_maximum(monkeypatch, status, elapsed, counts):
    async def scenario():
        async with home(monkeypatch) as h:
            # Fixed same local day, and well beyond the gap: only the daily maximum can refuse this dose.
            h.now = datetime(2026, 12, 5, 8, 0, 1, tzinfo=timezone.utc)  # 16:00 Taipei
            await h.conn.execute(
                "UPDATE medication SET max_daily_doses = 1, min_interval_minutes = 60 WHERE med_id = $1", h.med_id)
            first = await h.dose(timedelta(hours=8), status)
            await h.asked_family(first, timedelta(hours=8), "expired", elapsed)
            second = await h.dose(timedelta(minutes=1))
            (row,) = await h.conn.fetch(dose_safety.FACTS_SQL, h.u_id, [second], h.now, "Asia/Taipei")
            assert row["taken_that_day"] == int(counts)
            assert row["last_taken_at"] == (h.now - timedelta(hours=8) if counts else None)
            assert row["last_taken_pending"] is counts
            if counts:
                with pytest.raises(dose_safety.DailyMaxReached) as refused:
                    await dose_safety.check(h.conn, h.u_id, [second], at=h.now)
                assert refused.value.detail == "daily_max_reached"
            else:
                await dose_safety.check(h.conn, h.u_id, [second], at=h.now)
    asyncio.run(scenario())


def test_saying_yes_in_a_chat_starts_a_visit_that_was_waiting(monkeypatch):
    """While 小慈 waits before it looks again, calling it by name worked but agreeing in a chat was refused."""
    from app.services.tool_registry import ServerCareBackend

    async def scenario():
        async with home(monkeypatch) as h:
            monkeypatch.setattr(config, "REACHY_DEMO_MODE", True)
            dose = await h.dose()
            waiting = await h.visit(dose, "queued", {"demo_search": {"demo_round": 2, "active": False}},
                                    not_before=h.now + timedelta(minutes=10))
            slot = schedule_slot(await h.conn.fetchval("SELECT intake_time_stamp FROM intake WHERE intk_id = $1", dose))
            await h.conn.execute("UPDATE reachy_task SET slot_time = $2 WHERE task_id = $1", waiting, slot)
            chat = ServerCareBackend(h.u_id, str(uuid.uuid4()), None, "zh-TW", pool=lambda: Pool(h.conn),
                                     native_medication_visit=True)
            answer = await chat.start_pill_intake_detection(medication_name="Acetal")
            assert answer["state"] == "medicine_visit_queued" and answer["task_id"] == str(waiting)
            assert await h.conn.fetchval("SELECT not_before FROM reachy_task WHERE task_id = $1", waiting) is None
    asyncio.run(scenario())


def test_familys_late_not_taken_joins_a_visit_already_waiting_for_the_dose(monkeypatch):
    """Codex review of 5 Dec 2026: a visit already queued for the dose was re-armed without family's answer. It keeps
    its own time (it may wait for a meal)."""
    async def scenario():
        async with home(monkeypatch) as h:
            dose = await h.dose(stats="pending_confirmation")
            later = h.now + timedelta(minutes=20)
            waiting = await h.visit(dose, "queued", {"why": "earlier"}, not_before=later)
            slot = schedule_slot(await h.conn.fetchval("SELECT intake_time_stamp FROM intake WHERE intk_id = $1", dose))
            await h.conn.execute("UPDATE reachy_task SET slot_time = $2 WHERE task_id = $1", waiting, slot)
            await dose_confirmation.resolve(h.conn, await h.asked_family(dose, timedelta(minutes=10)), None, "not_taken")
            assert await h.queued() == [([dose], "upcoming", {"why": "earlier", "family_said_no": True})]
            assert await h.conn.fetchval("SELECT not_before FROM reachy_task WHERE task_id = $1", waiting) == later
    asyncio.run(scenario())


@pytest.mark.parametrize("legacy, asked_after_expiry", [(False, True), (True, True), (True, False)])
@pytest.mark.parametrize("dashboard", [False, True])
def test_family_taken_keeps_the_requests_camera_start(monkeypatch, legacy, asked_after_expiry, dashboard):
    """A pill watched before expiry can be filed just after it; old rows still use only created_at."""
    from app.services import schedule

    async def scenario():
        async with home(monkeypatch) as h:
            h.now = h.now.replace(second=0, microsecond=0)
            dose = await h.dose(timedelta(hours=1))
            await h.dose(-timedelta(hours=1))  # scheduled next dose: the first expires at h.now
            started = h.now - timedelta(seconds=30)
            asked = h.now + timedelta(seconds=30) if asked_after_expiry else started
            monkeypatch.setattr(schedule, "current_time", lambda: asked)
            await h.conn.execute("UPDATE medication SET pills_remaining = 5 WHERE med_id = $1", h.med_id)
            if legacy:
                # An old request omits started_at entirely, so the migrated column is NULL.
                request = await h.asked_family(dose, h.now - asked)
                await h.conn.execute("UPDATE intake SET intake_stats = 'pending_confirmation' WHERE intk_id = $1", dose)
            else:
                request = await dose_confirmation.create(
                    h.conn, u_id=h.u_id, task_id=None, intk_ids=[dose], source="patient_claim",
                    evidence=None, started_at=started)
            row = await h.conn.fetchrow("SELECT * FROM dose_confirmation WHERE confirmation_id = $1",
                                        uuid.UUID(str(request)))
            assert row["created_at"] == asked
            assert row["started_at"] == (None if legacy else started)
            assert await h.conn.fetchval(
                "SELECT intake_stats FROM intake WHERE intk_id = $1", dose) == "pending_confirmation"
            monkeypatch.setattr(schedule, "current_time", lambda: h.now + timedelta(minutes=10))
            if dashboard:
                result = await dose_confirmation.answer_on_dashboard(h.conn, h.u_id, dose, "taken")
            else:
                result = await dose_confirmation.resolve(h.conn, request, None, "taken")
            refused = legacy and asked_after_expiry
            assert result["resolution"] == ("expired" if refused else "confirmed")
            assert result["intk_ids"] == ([] if refused else [dose])
            assert result["refused"] == ([{"intk_id": dose, "detail": "dose_expired"}] if refused else [])
            intake = await h.conn.fetchrow("SELECT * FROM intake WHERE intk_id = $1", dose)
            assert intake["intake_stats"] == ("pending" if refused else "taken")
            assert intake["actual_intake_time"] == (None if refused else asked)
            assert await h.conn.fetchval(
                "SELECT pills_remaining FROM medication WHERE med_id = $1", h.med_id) == (5 if refused else 4)
    asyncio.run(scenario())


def test_camera_started_after_expiry_is_still_refused_at_create(monkeypatch):
    from app.services import schedule

    async def scenario():
        async with home(monkeypatch) as h:
            h.now = h.now.replace(second=0, microsecond=0)
            dose = await h.dose(timedelta(hours=1))
            await h.dose(-timedelta(hours=1))
            monkeypatch.setattr(schedule, "current_time", lambda: h.now + timedelta(minutes=1))
            with pytest.raises(dose_safety.DoseExpired):
                await dose_confirmation.create(
                    h.conn, u_id=h.u_id, task_id=None, intk_ids=[dose], source="patient_claim",
                    evidence=None, started_at=h.now + timedelta(seconds=30))
            assert await h.conn.fetchval("SELECT intake_stats FROM intake WHERE intk_id = $1", dose) == "pending"
            assert await h.conn.fetchval("SELECT COUNT(*) FROM dose_confirmation WHERE u_id = $1", h.u_id) == 0
            assert await h.conn.fetchval("SELECT COUNT(*) FROM notification_outbox WHERE u_id = $1", h.u_id) == 0
    asyncio.run(scenario())


@pytest.mark.parametrize("status", ["queued", "in_progress"])
@pytest.mark.parametrize("same_dose", [False, True])
def test_visits_join_doses_without_losing_or_duplicating_them(monkeypatch, status, same_dose):
    """A slot collision accumulates doses atomically, including retries held until a running visit ends."""
    from app.services import family_call, visits

    async def scenario():
        async with home(monkeypatch) as h:
            first = await h.dose()
            if same_dose:
                second = first
            else:
                h.med_id = await h.conn.fetchval(
                    "INSERT INTO medication (u_id, med_name, schedule_time, pill_prescribed, is_active) "
                    "VALUES ($1, 'Zinc', '{}'::jsonb, 30, TRUE) RETURNING med_id", h.u_id)
                second = await h.dose()
            slot = schedule_slot(h.now - timedelta(minutes=5))
            # Start with the higher id, so ascending order is tested as well as accumulation.
            task = await visits.send(h.conn, h.u_id, "use_reachy", [second], now=h.now, slot=slot)
            await h.conn.execute("UPDATE reachy_task SET status = $2 WHERE task_id = $1::uuid", task, status)
            later = h.now + timedelta(hours=1)
            for dose, until, detail in (
                    (second, later, {"family_said_no": True}),
                    (first, h.now + timedelta(minutes=30), None),
                    (second, h.now + timedelta(minutes=30), None)):
                assert await visits.send(h.conn, h.u_id, "dose_late", [dose], now=h.now, slot=slot,
                                         until=until, detail=detail) == task
            assert await h.conn.fetchval("SELECT COUNT(*) FROM reachy_task WHERE u_id = $1", h.u_id) == 1
            row = await h.conn.fetchrow("SELECT * FROM reachy_task WHERE task_id = $1::uuid", task)
            expected = sorted({first, second})
            if status == "queued":
                assert list(row["intk_ids"]) == expected
                assert row["expires_at"] == later
                assert reachy_tasks._detail(row)["family_said_no"] is True
            else:
                assert list(row["intk_ids"]) == [second]  # the running payload is never reset
                retry = reachy_tasks._detail(row)["retry_due"]
                assert retry["intk_ids"] == expected
                assert datetime.fromisoformat(retry["expires_at"]) == later
                assert retry["family_said_no"] is True
                await h.conn.execute(
                    "UPDATE reachy_task SET lease_owner = $2 WHERE task_id = $1::uuid", task, h.device)
                monkeypatch.setattr(family_call, "after_visit_soon", Mock())
                await reachy_tasks.set_status(h.u_id, str(h.device), task, "completed", {})
                assert await h.queued() == [(expected, "missed_retry", {"family_said_no": True})]
    asyncio.run(scenario())


@pytest.mark.parametrize("close_by", ["dashboard", "line", "expiry", "reset"])
@pytest.mark.parametrize("answer", ["taken", "not_taken"])
def test_closed_confirmation_cancels_failed_buttons_and_reminders(monkeypatch, close_by, answer):
    """Real outbox retries stop at closure; other requests/kinds and in-flight sends retain their rows."""
    from app.services import dose_reset, outbox, outbox_dispatcher

    async def scenario():
        async with home(monkeypatch) as h:
            monkeypatch.setattr(dose_confirmation, "get_pool", lambda: Pool(h.conn))
            monkeypatch.setattr(outbox_dispatcher, "get_pool", lambda: Pool(h.conn))
            monkeypatch.setattr(outbox_dispatcher, "_stopping", False)
            dose = await h.dose(stats="pending_confirmation")
            request = await h.asked_family(dose, timedelta(minutes=1))
            contacts = []
            for name in ("Amy", "Ben"):
                contacts.append(await h.conn.fetchval(
                    "INSERT INTO family_contacts (u_id, name, line_id, verified, relationship, notify_missed) "
                    "VALUES ($1, $2, $3, TRUE, 'child', TRUE) RETURNING id", h.u_id, name, "U-" + name))
            for contact in contacts:
                await outbox.enqueue(
                    h.conn, u_id=h.u_id, recipient_line_id="U-family", recipient_contact_id=contact,
                    kind="dose_confirm", priority=1, messages=[{"type": "text", "text": "buttons"}],
                    dedupe_key=f"dose_confirm:{request}:{contact}")
            await dose_confirmation._remind(h.conn, str(request), h.now)
            # Exercise the dispatcher's real failed/backoff write for both request and reminder rows.
            send = AsyncMock(return_value={"status": "failed", "error": "offline"})
            monkeypatch.setattr(outbox_dispatcher, "_send", send)
            dispatch_at = h.now + timedelta(seconds=1)
            assert await outbox_dispatcher.dispatch_once(dispatch_at) == 4
            assert send.await_count == 4
            await h.conn.execute(
                "UPDATE notification_outbox SET status='queued' WHERE dedupe_key=$1",
                f"dose_confirm_reminder:{request}:{contacts[1]}")
            targets = await h.conn.fetch("SELECT outbox_id FROM notification_outbox WHERE u_id=$1", h.u_id)

            # Deliberately use a matching key with other kinds too: kind is part of the cancellation boundary.
            for index, (kind, prefix, status) in enumerate([
                ("dose_video", f"dose_confirm:{request}", "failed"),
                ("taken", f"dose_confirm_reminder:{request}", "queued"),
                ("double_dose_alert", f"alert:{request}", "failed"),
                ("dose_confirm", f"dose_confirm:{request}", "sending"),
                ("dose_confirm", f"dose_confirm_reminder:{request}", "accepted"),
                ("dose_confirm", f"dose_confirm:{uuid.uuid4()}", "failed"),
            ]):
                await h.conn.execute(
                    "INSERT INTO notification_outbox (dedupe_key,u_id,recipient_line_id,kind,priority,payload,"
                    "status,next_attempt_at,last_error) VALUES ($1,$2,'U-family',$3,1,'{}',$4,$5,'unchanged')",
                    f"{prefix}:keep{index}", h.u_id, kind, status, h.now + timedelta(days=1))
            kept = await h.conn.fetch(
                "SELECT * FROM notification_outbox WHERE u_id=$1 AND last_error='unchanged' ORDER BY outbox_id", h.u_id)
            if close_by == "dashboard":
                result = await dose_confirmation.answer_on_dashboard(h.conn, h.u_id, dose, answer)
                assert result["status"] == "resolved" and result["resolution"] == (
                    "confirmed" if answer == "taken" else "denied")
            elif close_by == "line":
                result = await dose_confirmation.handle_postback(
                    h.conn, dose_confirmation.sign_postback("dose_confirm", str(request), answer, contacts[1]), "U-Ben")
                assert result["status"] == "resolved" and result["resolution"] == (
                    "confirmed" if answer == "taken" else "denied")
            elif close_by == "expiry":
                await dose_confirmation.maintenance(h.now + dose_confirmation.MIN_ANSWER_WINDOW)
            else:
                monkeypatch.setattr(config, "REACHY_DEMO_MODE", True)
                monkeypatch.setattr(dose_reset, "get_pool", lambda: Pool(h.conn))
                monkeypatch.setattr(dose_reset, "require_idle", Mock())
                monkeypatch.setattr(dose_reset.schedule, "current_time", lambda: h.now)
                assert (await dose_reset.reset_today(h.u_id))["confirmations_closed"] == 1
            if close_by in ("expiry", "reset"):
                assert await h.conn.fetchval(
                    "SELECT resolution FROM dose_confirmation WHERE confirmation_id=$1", request) == "expired"
            for row in targets:
                closed = await h.conn.fetchrow("SELECT status,last_error FROM notification_outbox WHERE outbox_id=$1",
                                              row["outbox_id"])
                assert dict(closed) == {"status": "cancelled", "last_error": "confirmation_closed"}
            assert await h.conn.fetch(
                "SELECT * FROM notification_outbox WHERE u_id=$1 AND last_error='unchanged' ORDER BY outbox_id", h.u_id) == kept
            send.reset_mock()
            send.return_value = {"status": "accepted"}
            await outbox_dispatcher.dispatch_once(h.now + timedelta(minutes=10))
            target_ids = {row["outbox_id"] for row in targets}
            assert not any(call.args[0]["outbox_id"] in target_ids for call in send.await_args_list)
            if close_by != "line":  # LINE answers still deliver their acknowledgement and notice.
                send.assert_not_awaited()
    asyncio.run(scenario())
