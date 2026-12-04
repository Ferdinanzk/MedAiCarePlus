"""Demo absence retries against PostgreSQL TEMP tables, with the real queue/lease SQL.

Run with RUN_DEMO_DB_TESTS=1 in a disposable app container. All accessed tables
are shadowed, SQL/Python clocks agree, and outbound/background services are stubbed.
"""
import asyncio
import json
import os
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, Mock, patch

import pytest

from app import config
from app.jobs import missed_dose_job
from app.services import demo_medicine as demo
from app.services import family_call, memory, reachy_tasks

pytestmark = pytest.mark.skipif(os.getenv("RUN_DEMO_DB_TESTS") != "1", reason="isolated PostgreSQL check is opt-in")
T0 = datetime(2026, 11, 30, 0, 0, 0, 123456, tzinfo=timezone.utc)
DEVICE = "00000000-0000-0000-0000-000000000001"


class ClockConnection:
    """Run actual SQL on asyncpg, replacing only NOW() with the scenario's clock."""
    def __init__(self, conn):
        self.conn, self.now = conn, T0

    def __getattr__(self, name):
        method = getattr(self.conn, name)
        if name not in ("execute", "fetch", "fetchrow", "fetchval"):
            return method

        async def call(query, *args):
            return await method(query.replace("NOW()", f"TIMESTAMPTZ '{self.now.isoformat()}'"), *args)
        return call


class Pool:
    def __init__(self, conn):
        self.conn = conn

    @asynccontextmanager
    async def acquire(self):
        yield self.conn


@asynccontextmanager
async def database(retries=3, demo_mode=True):
    import asyncpg
    raw = await asyncpg.connect(os.environ["DATABASE_URL"])
    conn = ClockConnection(raw)
    try:
        # Copy types, never production defaults/sequences/data. Hide public from
        # subsequent queries too: a missed shadow must fail rather than read it.
        for table in ("user", "medication", "intake", "reachy_task", "reachy_device", "notification_settings",
                      "conversation", "dose_confirmation", "family_contacts", "notification_outbox", "notification"):
            await raw.execute(f'CREATE TEMP TABLE "{table}" (LIKE public."{table}")')
            columns = await raw.fetch("SELECT attname FROM pg_attribute WHERE attrelid = $1::regclass "
                                      "AND attnum > 0 AND NOT attisdropped", f'pg_temp."{table}"')
            for column in columns:
                quoted = column["attname"].replace('"', '""')
                await raw.execute(f'ALTER TABLE pg_temp."{table}" ALTER COLUMN "{quoted}" DROP NOT NULL')
        await raw.execute("SET search_path TO pg_temp, pg_catalog")
        await conn.execute("ALTER TABLE reachy_task ALTER COLUMN status SET DEFAULT 'queued', "
                           "ALTER COLUMN attempt SET DEFAULT 1, ALTER COLUMN detail SET DEFAULT '{}'::jsonb, "
                           "ALTER COLUMN created_at SET DEFAULT NOW()")
        await conn.execute("CREATE UNIQUE INDEX retry_task_id ON reachy_task(task_id)")
        await conn.execute("CREATE UNIQUE INDEX retry_open_slot ON reachy_task(u_id,slot_time) "
                           "WHERE status IN ('queued','leased','searching','in_progress')")
        await conn.execute("CREATE TEMP SEQUENCE retry_outbox_id")
        await conn.execute("ALTER TABLE notification_outbox ALTER COLUMN outbox_id "
                           "SET DEFAULT nextval('retry_outbox_id')")
        await conn.execute("CREATE UNIQUE INDEX retry_outbox_dedupe ON notification_outbox(dedupe_key)")
        await conn.execute('INSERT INTO "user"(u_id,name,line_id,reachy_meal_retry) '
                           "VALUES(1,'Demo Patient','patient-line',TRUE),(2,'Other Patient','other-line',TRUE)")
        await conn.execute("INSERT INTO medication(med_id,u_id,med_name,is_active,schedule_time) "
                           "VALUES(11,1,'Acetal 500mg',TRUE,'{}')")
        await conn.execute("INSERT INTO intake(intk_id,u_id,med_id,intake_stats,intake_time_stamp, "
                           "reminder_sent,missed_reminders_sent,taken_notified) VALUES "
                           "(101,1,11,'pending',$1,TRUE,0,FALSE),(102,1,11,'taken',$1,TRUE,0,FALSE), "
                           "(201,2,11,'pending',$1,TRUE,0,FALSE)", T0)
        await conn.execute("INSERT INTO notification_settings(u_id,remind_after_retries,remind_after_minutes, "
                           "remind_before_minutes,overdose_protection) VALUES(1,$1,10,5,FALSE)", retries)
        await conn.execute("INSERT INTO reachy_device(device_id,u_id,last_seen_at,auto_record) "
                           "VALUES($1::uuid,1,$2,TRUE)", DEVICE, T0)
        await conn.execute("INSERT INTO family_contacts(id,u_id,line_id,verified,relationship,notify_skipped) VALUES "
                           "(1,1,'guardian-line',TRUE,'guardian',TRUE), "
                           "(2,1,'unverified-line',FALSE,'guardian',TRUE), "
                           "(3,1,'optout-line',TRUE,'guardian',FALSE), "
                           "(4,2,'other-guardian-line',TRUE,'guardian',TRUE)")
        consent = {scope: {"granted": True, "terms_version": config.TERMS_VERSION}
                   for scope in ("core", "robot_camera")}

        class ClockDatetime(datetime):
            @classmethod
            def now(cls, tz=None):
                return conn.now.astimezone(tz) if tz else conn.now.replace(tzinfo=None)

        with patch.object(config, "REACHY_DEMO_MODE", demo_mode), patch.object(config, "LIVE_VOICE_TEST", False), \
                patch.object(demo, "get_pool", return_value=Pool(conn)), \
                patch.object(reachy_tasks, "get_pool", return_value=Pool(conn)), \
                patch.object(missed_dose_job, "get_pool", return_value=Pool(conn)), \
                patch.object(demo, "datetime", ClockDatetime), patch.object(reachy_tasks, "datetime", ClockDatetime), \
                patch.object(missed_dose_job, "datetime", ClockDatetime), \
                patch.object(reachy_tasks.schedule, "current_time", side_effect=lambda: conn.now), \
                patch.object(demo.consent_service, "fetch_state", AsyncMock(return_value=consent)), \
                patch.object(reachy_tasks, "enqueue_reachy_task", new=reachy_tasks._enqueue), \
                patch.object(memory, "call_name", AsyncMock(return_value=None)), \
                patch.object(demo.outbox, "wake"), patch.object(family_call, "after_visit_soon"), \
                patch.object(missed_dose_job.outbox, "enqueue_text", AsyncMock(return_value=False)) as line, \
                patch.object(missed_dose_job, "_last_run_at", T0):
            yield conn, line
    finally:
        await raw.close()


async def row(conn, tid):
    return await conn.fetchrow("SELECT * FROM reachy_task WHERE task_id=$1::uuid", str(tid))


async def queued(conn):
    return await conn.fetch("SELECT * FROM reachy_task WHERE status='queued'")


async def dose_status(conn):
    return await conn.fetchval("SELECT intake_stats FROM intake WHERE intk_id=101")


async def start(conn, *, ids=None, reason="upcoming"):
    async with conn.transaction():
        tid = await reachy_tasks.enqueue_reachy_task(
            conn, 1, T0, ids or [101], reason, conn.now + timedelta(minutes=1), at=conn.now)
    payload = await reachy_tasks._lease_once(1, DEVICE)
    assert payload["task_id"] == tid
    await reachy_tasks.set_status(1, DEVICE, tid, "searching", {})
    return tid


async def end_search(conn, *, stages=False):
    started = conn.now
    for seconds in ((16, 25, 30) if stages else (30,)):
        conn.now = started + timedelta(seconds=seconds)
        await demo.sweep(conn.now)


def test_first_absence_queues_one_round_two_after_ten_seconds_and_keeps_doses_pending(caplog):
    async def scenario():
        async with database() as (conn, _):
            tid = await start(conn, ids=[101, 102])
            stale = await row(conn, tid)
            await end_search(conn)
            async with conn.transaction():
                await demo.expire(conn, stale, conn.now)
            await demo.sweep(conn.now)
            old = await row(conn, tid)
            meta = demo.detail(old)
            successor, = await queued(conn)
            assert old["status"] == "not_found" and old["finished_at"] == conn.now
            assert meta["reason"] == "demo_patient_absent" and meta["demo_waiting"] is False
            assert meta["demo_search"]["demo_round"] == 1 and meta["demo_search"]["demo_rounds"] == 3
            assert meta["demo_search"]["retry_task"] == str(successor["task_id"])
            assert successor["intk_ids"] == [101] and successor["slot_time"] == old["slot_time"]
            assert successor["reason"] == "upcoming"
            assert successor["not_before"] == conn.now + timedelta(seconds=10)
            assert successor["expires_at"] >= successor["not_before"] + timedelta(minutes=15)
            assert demo.detail(successor)["demo_search"] == {
                "started_at": successor["not_before"].isoformat(), "active": False,
                "reminded": False, "demo_retry": True, "demo_round": 2, "demo_rounds": 3, "retry_seconds": 10}
            assert await dose_status(conn) == "pending"
            assert await conn.fetchval("SELECT intake_stats FROM intake WHERE intk_id=102") == "taken"
            assert await conn.fetchval("SELECT intake_stats FROM intake WHERE intk_id=201") == "pending"
            assert await conn.fetchval("SELECT count(*) FROM notification_outbox") == 1
            assert sum("patient absent (round 1 of 3); 小慈 tries again in 10 s as" in r.message
                       for r in caplog.records) == 1
    with caplog.at_level("INFO", logger=demo.__name__):
        asyncio.run(scenario())


def test_real_lease_waits_until_exactly_ten_seconds_and_search_clock_starts_then():
    async def scenario():
        async with database() as (conn, _):
            await start(conn)
            await end_search(conn)
            successor, = await queued(conn)
            conn.now += timedelta(seconds=9, microseconds=999999)
            assert await reachy_tasks._lease_once(1, DEVICE) is None
            assert not await reachy_tasks.task_due(conn, 1)
            conn.now += timedelta(microseconds=1)
            assert await reachy_tasks.task_due(conn, 1)
            payload = await reachy_tasks._lease_once(1, DEVICE)
            assert payload["task_id"] == str(successor["task_id"]) and payload["reason"] == "upcoming"
            assert "wake" not in payload and "medicine_wake" not in payload and "handoff" not in payload
            payload = await reachy_tasks.set_status(1, DEVICE, payload["task_id"], "searching", {})
            assert payload["demo_search"]["started_at"] == conn.now.isoformat()
            assert payload["demo_search"]["demo_round"] == 2
    asyncio.run(scenario())


@pytest.mark.parametrize("retries", [-1, 0, 1, 2, 3, None, "missing"])
@pytest.mark.parametrize("family_stage", [False, True])
def test_round_limit_leaves_dose_open_and_sends_exactly_one_final_family_text(retries, family_stage):
    async def scenario():
        async with database(retries=None if retries == "missing" else retries) as (conn, _):
            if retries == "missing":
                await conn.execute("DELETE FROM notification_settings")
            tid = await start(conn)
            total = 3 if retries in (None, "missing") else max(1, retries)
            for round_no in range(1, total + 1):
                await end_search(conn, stages=family_stage)
                ended = await row(conn, tid)
                assert demo.detail(ended)["demo_search"]["demo_round"] == round_no
                if round_no < total:
                    assert await conn.fetchval("SELECT count(*) FROM notification_outbox "
                                               "WHERE recipient_line_id='guardian-line'") == 0
                    assert await dose_status(conn) == "pending"
                    assert demo.detail(ended)["demo_waiting"] is False
                    successor, = await queued(conn)
                    conn.now = successor["not_before"]
                    payload = await reachy_tasks._lease_once(1, DEVICE)
                    tid = payload["task_id"]
                    # Device cannot replace the server's round counter or LINE flags.
                    await reachy_tasks.set_status(1, DEVICE, tid, "searching",
                                                 {"demo_search": {"demo_round": 99, "family_alerted": True}})
            assert await queued(conn) == []
            assert await dose_status(conn) == "pending"
            assert demo.detail(ended)["demo_waiting"] is True
            assert demo.detail(ended)["demo_waiting_ids"] == [101]
            assert await conn.fetchval("SELECT count(*) FROM reachy_task") == total
            # Repeated expiry with a stale row cannot repeat the final text.
            await demo.expire(conn, ended, conn.now)
            notices = await conn.fetch("SELECT dedupe_key,recipient_line_id,payload FROM notification_outbox")
            assert {n["recipient_line_id"] for n in notices} == {"patient-line", "guardian-line"}
            final = [n for n in notices if ":30:" in n["dedupe_key"]]
            assert len(final) == 1
            assert str(ended["task_id"]) in final[0]["dedupe_key"]
            assert [n for n in notices if n["recipient_line_id"] == "guardian-line"] == final
            assert json.loads(final[0]["payload"])["messages"] == [{"type": "text", "text":
                f"用藥提醒：Demo Patient還沒有吃藥。小慈找了{total}次都沒有找到人，請您聯絡關心一下。\n"
                "藥物：Acetal 500mg\nDemo Patient回來後說「小慈」，就可以繼續這次服藥。"}]
    asyncio.run(scenario())


@pytest.mark.parametrize("status", ["taken", "pending_confirmation", "skipped"])
@pytest.mark.parametrize("when", ["during_search", "between_rounds"])
def test_closed_doses_end_chain_without_more_notices_or_leases(status, when):
    async def scenario():
        async with database() as (conn, _):
            await start(conn)
            if when == "between_rounds":
                await end_search(conn)
            await conn.execute("UPDATE intake SET intake_stats=$1 WHERE intk_id=101", status)
            conn.now += timedelta(seconds=40)
            await demo.sweep(conn.now)
            assert await reachy_tasks._lease_once(1, DEVICE) is None
            await reachy_tasks.maintenance(conn.now)
            assert await queued(conn) == [] and await dose_status(conn) == status
            assert await conn.fetchval("SELECT count(*) FROM notification_outbox") == 1
            assert await conn.fetchval("SELECT count(*) FROM reachy_task WHERE detail->>'demo_waiting'='true'") == 0
    asyncio.run(scenario())


@pytest.mark.parametrize("round_no", [1, 2])
def test_found_patient_stops_chain_even_if_robot_later_reports_absence(round_no):
    async def scenario():
        async with database() as (conn, _):
            tid = await start(conn)
            if round_no == 2:
                await end_search(conn)
                successor, = await queued(conn)
                conn.now = successor["not_before"]
                tid = (await reachy_tasks._lease_once(1, DEVICE))["task_id"]
                await reachy_tasks.set_status(1, DEVICE, tid, "searching", {})
            await reachy_tasks.set_status(1, DEVICE, tid, "in_progress", {})
            conn.now += timedelta(seconds=31)
            await demo.sweep(conn.now)
            assert await dose_status(conn) == "pending" and await queued(conn) == []
            assert demo.detail(await row(conn, tid))["demo_search"]["retry_stopped"] is True
            await reachy_tasks.set_status(1, DEVICE, tid, "not_found", {"reason": "medicine_patient_absent"})
            assert await queued(conn) == [] and await dose_status(conn) == "pending"
            family_call.after_visit_soon.assert_not_called()
            text = json.loads(await conn.fetchval("SELECT payload FROM notification_outbox "
                                                  "WHERE recipient_line_id='guardian-line'"))["messages"][0]["text"]
            assert "還沒有吃藥" in text and "沒有找到人" not in text   # found, then lost from view
    asyncio.run(scenario())


@pytest.mark.parametrize("armed", [False, True])
def test_robot_absence_path_and_repeated_status_queue_exactly_one_successor(armed):
    async def scenario():
        async with database() as (conn, _):
            tid = await start(conn)
            if not armed:
                await conn.execute("UPDATE reachy_task SET detail='{}' WHERE task_id=$1::uuid", tid)
            conn.now += timedelta(seconds=30)
            for _ in range(2):
                await reachy_tasks.set_status(1, DEVICE, tid, "not_found", {"reason": "medicine_patient_absent"})
            successor, = await queued(conn)
            assert successor["not_before"] == conn.now + timedelta(seconds=10)
            assert demo.detail(successor)["demo_search"]["demo_round"] == 2
            assert await dose_status(conn) == "pending"
            family_call.after_visit_soon.assert_not_called()
    asyncio.run(scenario())


@pytest.mark.parametrize("path", ["sweep", "robot"])
def test_demo_off_keeps_first_absence_terminal(path):
    async def scenario():
        async with database(demo_mode=False) as (conn, _):
            tid = await start(conn)
            if path == "sweep":
                await end_search(conn)
            else:
                await reachy_tasks.set_status(1, DEVICE, tid, "not_found", {"reason": "medicine_patient_absent"})
            meta = demo.detail(await row(conn, tid))
            assert meta["demo_waiting"] is True and meta["demo_waiting_ids"] == [101]
            assert await dose_status(conn) == "pending" and await queued(conn) == []
            assert "demo_round" not in meta["demo_search"]
            family_call.after_visit_soon.assert_not_called()
    asyncio.run(scenario())


@pytest.mark.parametrize("retries, total", [(0, 1), (1, 1), (3, 3), (None, 3), ("missing", 3)])
def test_unarmed_absence_uses_the_same_call_limit(retries, total):
    async def scenario():
        async with database(retries=None if retries == "missing" else retries) as (conn, _):
            if retries == "missing":
                await conn.execute("DELETE FROM notification_settings")
            tid = await start(conn)
            await conn.execute("UPDATE reachy_task SET detail='{}' WHERE task_id=$1::uuid", tid)
            await reachy_tasks.set_status(1, DEVICE, tid, "not_found", {"reason": "medicine_patient_absent"})
            meta = demo.detail(await row(conn, tid))
            assert meta["demo_search"]["demo_rounds"] == total
            assert meta["demo_waiting"] is (total == 1)
            assert len(await queued(conn)) == (0 if total == 1 else 1)
            assert await dose_status(conn) == "pending"
            family_call.after_visit_soon.assert_not_called()
    asyncio.run(scenario())


@pytest.mark.parametrize("status", ["pending", "missed"])
def test_final_absence_preserves_dose_status_even_with_legacy_family_help_flag(status):
    async def scenario():
        async with database(retries=1) as (conn, _):
            tid = await start(conn)
            await conn.execute("UPDATE intake SET intake_stats=$1 WHERE intk_id=101", status)
            await conn.execute("UPDATE reachy_task SET detail=jsonb_set(detail, "
                               "'{demo_search,family_alerted}', 'true') WHERE task_id=$1::uuid", tid)
            for _ in range(2):
                await reachy_tasks.set_status(1, DEVICE, tid, "not_found", {"reason": "medicine_patient_absent"})
            assert await dose_status(conn) == status
            assert await queued(conn) == []
            assert await conn.fetchval("SELECT count(*) FROM notification_outbox "
                                       "WHERE recipient_line_id='guardian-line'") == 1
            family_call.after_visit_soon.assert_not_called()
    asyncio.run(scenario())


def test_completed_visit_with_open_dose_keeps_family_call_check():
    async def scenario():
        async with database() as (conn, _):
            tid = await start(conn)
            await reachy_tasks.set_status(1, DEVICE, tid, "in_progress", {})
            await reachy_tasks.set_status(1, DEVICE, tid, "completed", {})
            assert await dose_status(conn) == "pending"
            family_call.after_visit_soon.assert_called_once_with(1, [101])
    asyncio.run(scenario())


@pytest.mark.parametrize("reason", ["checkin", "family_call"])
def test_nonmedicine_task_does_not_arm_or_retry(reason):
    async def scenario():
        async with database() as (conn, _):
            tid = await start(conn, reason=reason)
            assert "demo_search" not in demo.detail(await row(conn, tid))
            await reachy_tasks.set_status(1, DEVICE, tid, "not_found", {"reason": "medicine_patient_absent"})
            assert await dose_status(conn) == "pending" and await queued(conn) == []
            assert await conn.fetchval("SELECT count(*) FROM notification_outbox") == 0
    asyncio.run(scenario())


def test_each_round_gets_its_own_line_keys_with_no_repeat_within_a_round():
    async def scenario():
        async with database(retries=2) as (conn, _):
            first = await start(conn)
            await end_search(conn, stages=True)
            successor, = await queued(conn)
            conn.now = successor["not_before"]
            second = (await reachy_tasks._lease_once(1, DEVICE))["task_id"]
            await reachy_tasks.set_status(1, DEVICE, second, "searching", {})
            await reachy_tasks.set_status(1, DEVICE, second, "searching", {})
            await end_search(conn, stages=True)
            await demo.sweep(conn.now)
            keys = await conn.fetch("SELECT dedupe_key FROM notification_outbox")
            expected = {f"demo_medicine:{tid}:{stage}:{recipient}"
                        for tid in (first, second) for stage, recipient in ((0, "patient"), (16, "patient"))}
            expected.add(f"demo_medicine:{second}:30:1")
            assert {r["dedupe_key"] for r in keys} == expected
    asyncio.run(scenario())


@pytest.mark.parametrize("same_slot", [False, True])
def test_new_press_supersedes_old_chain_including_an_existing_queued_successor(same_slot):
    async def scenario():
        async with database() as (conn, _):
            await start(conn)
            await end_search(conn)
            successor, = await queued(conn)
            async with conn.transaction():
                fresh = await reachy_tasks.enqueue_reachy_task(
                    conn, 1, T0 if same_slot else conn.now, [101], "manual",
                    conn.now + timedelta(minutes=15), at=conn.now)
                await demo.begin(conn, fresh, conn.now)
            active, = await queued(conn)
            assert str(active["task_id"]) == fresh and active["not_before"] is None
            assert demo.detail(active)["demo_search"]["demo_round"] == 1
            assert "demo_rounds" not in demo.detail(active)["demo_search"]
            if not same_slot:
                assert (await row(conn, successor["task_id"]))["status"] == "aborted"
                async with conn.transaction():
                    await demo.expire(conn, successor, conn.now)
                assert len(await queued(conn)) == 1
            assert await dose_status(conn) == "pending"
    asyncio.run(scenario())


def test_maintenance_and_meal_switch_leave_live_demo_retry_queued():
    async def scenario():
        async with database() as (conn, _):
            await start(conn)
            await end_search(conn)
            successor, = await queued(conn)
            await reachy_tasks.maintenance(conn.now)
            async with conn.transaction():
                meal = await reachy_tasks.enqueue_reachy_task(
                    conn, 1, conn.now, [101], "missed_retry", conn.now + timedelta(minutes=30),
                    at=conn.now, not_before=conn.now + timedelta(minutes=20))
                await reachy_tasks.cancel_meal_retries(conn, 1)
            assert (await row(conn, meal))["status"] == "aborted"
            actual, = await queued(conn)
            assert actual["task_id"] == successor["task_id"] and actual["not_before"] == successor["not_before"]
            assert not await conn.fetchval(
                f"SELECT {reachy_tasks._meal_retry_sql('i', reachy_tasks._OPEN_SQL)} FROM intake i WHERE intk_id=101")
    asyncio.run(scenario())


def test_original_meal_retry_remains_a_meal_retry_after_search_is_armed():
    async def scenario():
        async with database() as (conn, _):
            tid = await start(conn, reason="missed_retry")
            await conn.execute("UPDATE reachy_task SET not_before=$2 WHERE task_id=$1::uuid", tid, T0)
            assert demo.detail(await row(conn, tid))["demo_search"]["demo_round"] == 1
            assert await conn.fetchval(
                f"SELECT {reachy_tasks._meal_retry_sql('i', reachy_tasks._OPEN_SQL)} FROM intake i WHERE intk_id=101")
    asyncio.run(scenario())


def test_dose_expiring_between_rounds_remains_unleasable_and_maintenance_cancels_retry():
    async def scenario():
        async with database() as (conn, _):
            await start(conn)
            await end_search(conn)
            successor, = await queued(conn)
            # A changed schedule now puts the pending dose past its halfway point.
            scheduled = T0.replace(second=0, microsecond=0)
            await conn.execute("UPDATE intake SET intake_time_stamp=$1 WHERE intk_id=101",
                               scheduled - timedelta(minutes=10))
            await conn.execute("INSERT INTO intake(intk_id,u_id,med_id,intake_stats,intake_time_stamp) "
                               "VALUES(103,1,11,'pending',$1)", scheduled + timedelta(minutes=5))
            await conn.execute("UPDATE notification_settings SET overdose_protection=TRUE")
            conn.now = successor["not_before"]
            assert await reachy_tasks._lease_once(1, DEVICE) is None
            await reachy_tasks.maintenance(conn.now)
            assert (await row(conn, successor["task_id"]))["status"] == "aborted"
            assert await dose_status(conn) == "pending"
    asyncio.run(scenario())


@pytest.mark.parametrize("phase", ["search", "waiting", "retry_search"])
@pytest.mark.parametrize("offline", [False, True])
def test_minute_job_does_not_queue_duplicate_or_mark_doses_missed_during_chain(phase, offline):
    async def scenario():
        async with database() as (conn, line):
            tid = await start(conn)
            if phase != "search":
                await end_search(conn)
            if phase == "retry_search":
                successor, = await queued(conn)
                conn.now = successor["not_before"]
                tid = (await reachy_tasks._lease_once(1, DEVICE))["task_id"]
                await reachy_tasks.set_status(1, DEVICE, tid, "searching", {})
            if offline:
                await conn.execute("UPDATE reachy_device SET last_seen_at=NULL")
            # Put the slot beyond both the normal retry and final missed thresholds.
            await conn.execute("UPDATE intake SET intake_time_stamp=$1 WHERE intk_id=101", T0 - timedelta(minutes=31))
            before = await conn.fetchval("SELECT count(*) FROM reachy_task")
            await missed_dose_job.check_missed_doses()
            assert await conn.fetchval("SELECT count(*) FROM reachy_task") == before
            assert await dose_status(conn) == "pending"
            line.assert_not_called()   # no reminder and no missed alert
    asyncio.run(scenario())
