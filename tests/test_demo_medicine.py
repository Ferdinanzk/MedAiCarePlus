"""Deadline behavior against PostgreSQL TEMP tables; nothing can reach the real outbox.

Run with RUN_DEMO_DB_TESTS=1 in a disposable app container. All tables shadow the
application tables on one connection and disappear when the connection closes.
"""
import asyncio
import json
import os
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import pytest

from app import config
from app.services import demo_medicine as demo
from app.services import dose_safety, reachy_tasks

pytestmark = pytest.mark.skipif(os.getenv("RUN_DEMO_DB_TESTS") != "1", reason="isolated PostgreSQL check is opt-in")
T0 = datetime(2026, 11, 23, 0, 0, 0, 123456, tzinfo=timezone.utc)


class Pool:
    def __init__(self, conn):
        self.conn = conn

    @asynccontextmanager
    async def acquire(self):
        yield self.conn


@asynccontextmanager
async def database():
    import asyncpg
    conn = await asyncpg.connect(os.environ["DATABASE_URL"])
    try:
        # shadow every table used by this service, including the durable outbox
        await conn.execute('''
            CREATE TEMP TABLE "user" (u_id int PRIMARY KEY, name text, line_id text);
            CREATE TEMP TABLE medication (med_id int PRIMARY KEY, med_name text, is_active bool);
            CREATE TEMP TABLE notification_settings (u_id int PRIMARY KEY, remind_after_retries int,
                medicine_search_seconds int DEFAULT 30, medicine_retry_seconds int DEFAULT 10,
                chat_rest_seconds int DEFAULT 600, updated_at timestamptz DEFAULT NOW());
            INSERT INTO notification_settings (u_id, remind_after_retries) VALUES (1, 0);
            CREATE TEMP TABLE intake (intk_id int PRIMARY KEY, u_id int, med_id int, intake_stats text,
                                     taken_notified bool DEFAULT FALSE);
            CREATE TEMP TABLE reachy_task (task_id uuid PRIMARY KEY, u_id int, slot_time timestamptz,
                intk_ids int[], reason text, status text, detail jsonb, finished_at timestamptz,
                lease_until timestamptz, created_at timestamptz DEFAULT NOW());
            CREATE TEMP TABLE family_contacts (id int, u_id int, line_id text, verified bool,
                                               relationship text, notify_skipped bool);
            CREATE TEMP TABLE notification_outbox (outbox_id bigserial PRIMARY KEY, dedupe_key text UNIQUE,
                u_id int, recipient_contact_id int, recipient_line_id text, kind text, priority int, payload jsonb);
            INSERT INTO "user" VALUES (1, 'Demo Patient', 'patient-line'), (2, 'Other Patient', 'other-line');
            INSERT INTO medication VALUES (11, 'Acetal 500mg', TRUE);
            INSERT INTO intake VALUES (101, 1, 11, 'pending', FALSE), (102, 1, 11, 'taken', FALSE),
                                      (201, 2, 11, 'pending', FALSE);
            INSERT INTO family_contacts VALUES
                (1,1,'guardian-line',TRUE,'guardian',TRUE),
                (2,1,'unverified-line',FALSE,'guardian',TRUE),
                (3,1,'optout-line',TRUE,'guardian',FALSE),
                (4,2,'other-guardian-line',TRUE,'guardian',TRUE);
        ''')
        consent = {"core": {"granted": True, "terms_version": config.TERMS_VERSION}}
        with patch.object(config, "REACHY_DEMO_MODE", True), patch.object(demo, "get_pool", return_value=Pool(conn)), \
                patch.object(demo.consent_service, "fetch_state", AsyncMock(return_value=consent)):
            yield conn
    finally:
        await conn.close()


async def task(conn, status="searching", ids=None):
    tid = uuid.uuid4()
    await conn.execute("INSERT INTO reachy_task (task_id,u_id,slot_time,intk_ids,reason,status,detail) "
                       "VALUES ($1,1,$2,$3,'manual',$4,'{}')", tid, T0, ids or [101], status)
    return tid


async def stages(conn):
    rows = await conn.fetch("SELECT dedupe_key,recipient_line_id,payload FROM notification_outbox ORDER BY outbox_id")
    return [(int(r["dedupe_key"].split(":")[2]), r["recipient_line_id"], json.loads(r["payload"])) for r in rows]


def test_acetal_reminds_at_sixteen_asks_family_at_twentyfive_and_skips_at_thirty():
    async def scenario():
        async with database() as conn:
            tid = await task(conn)
            await demo.begin(conn, tid, T0)
            await demo.begin(conn, tid, T0 + timedelta(seconds=3))
            await demo.sweep(T0 + timedelta(seconds=15.99))
            assert [(s,r) for s,r,_ in await stages(conn)] == [(0,"patient-line")]
            await demo.sweep(T0 + timedelta(seconds=16))
            await demo.sweep(T0 + timedelta(seconds=24.99))
            assert [(s,r) for s,r,_ in await stages(conn)] == [(0,"patient-line"),(16,"patient-line")]
            await demo.sweep(T0 + timedelta(seconds=25))
            await demo.sweep(T0 + timedelta(seconds=29.99))
            sent = await stages(conn)
            assert [(s,r) for s,r,_ in sent] == [(0,"patient-line"),(16,"patient-line"),(25,"guardian-line")]
            assert "協助" in sent[-1][2]["messages"][0]["text"]
            assert "跳過" not in sent[-1][2]["messages"][0]["text"]
            assert await conn.fetchval("SELECT intake_stats FROM intake WHERE intk_id=101") == "pending"
            assert await conn.fetchval("SELECT status FROM reachy_task WHERE task_id=$1", tid) == "searching"
            assert all("Acetal" in p["messages"][0]["text"] for _,_,p in sent)
            await demo.sweep(T0 + timedelta(seconds=30))
            await demo.sweep(T0 + timedelta(seconds=35))
            assert len(await stages(conn)) == 3
            assert await conn.fetchval("SELECT intake_stats FROM intake WHERE intk_id=101") == "skipped"
            assert await conn.fetchval("SELECT status FROM reachy_task WHERE task_id=$1", tid) == "not_found"
            assert await conn.fetchval("SELECT intake_stats FROM intake WHERE intk_id=201") == "pending"
    asyncio.run(scenario())


def test_verified_patient_cancels_deadline_and_never_gets_skip_notifications():
    async def scenario():
        async with database() as conn:
            tid = await task(conn)
            await demo.begin(conn, tid, T0)
            await conn.execute("UPDATE reachy_task SET status='in_progress' WHERE task_id=$1", tid)
            await demo.sweep(T0 + timedelta(seconds=31))
            assert [(s,r) for s,r,_ in await stages(conn)] == [(0,"patient-line")]
            assert await conn.fetchval("SELECT intake_stats FROM intake WHERE intk_id=101") == "pending"
    asyncio.run(scenario())


def test_patient_arriving_after_family_help_still_can_take_medicine():
    async def scenario():
        async with database() as conn:
            tid = await task(conn)
            await demo.begin(conn, tid, T0)
            await demo.sweep(T0 + timedelta(seconds=16))
            await demo.sweep(T0 + timedelta(seconds=25))
            await conn.execute("UPDATE reachy_task SET status='in_progress' WHERE task_id=$1", tid)
            await demo.sweep(T0 + timedelta(seconds=30))
            assert await conn.fetchval("SELECT intake_stats FROM intake WHERE intk_id=101") == "pending"
            assert [(s,r) for s,r,_ in await stages(conn)] == [(0,"patient-line"),(16,"patient-line"),(25,"guardian-line")]
    asyncio.run(scenario())


def test_restarting_after_family_stage_does_not_replay_patient_reminder():
    async def scenario():
        async with database() as conn:
            tid = await task(conn)
            await demo.begin(conn, tid, T0)
            await demo.sweep(T0 + timedelta(seconds=26))
            await demo.sweep(T0 + timedelta(seconds=27))
            await demo.sweep(T0 + timedelta(seconds=30))
            assert [(s,r) for s,r,_ in await stages(conn)] == [(0,"patient-line"),(25,"guardian-line")]
            assert await conn.fetchval("SELECT intake_stats FROM intake WHERE intk_id=101") == "skipped"
    asyncio.run(scenario())


def test_doses_taken_in_the_app_do_not_generate_late_search_alerts():
    async def scenario():
        async with database() as conn:
            tid = await task(conn)
            await demo.begin(conn, tid, T0)
            await conn.execute("UPDATE intake SET intake_stats='taken' WHERE intk_id=101")
            for seconds in (16,25,30):
                await demo.sweep(T0 + timedelta(seconds=seconds))
            assert [(s,r) for s,r,_ in await stages(conn)] == [(0,"patient-line")]
            assert await conn.fetchval("SELECT intake_stats FROM intake WHERE intk_id=101") == "taken"
    asyncio.run(scenario())


def test_restart_past_deadline_sends_only_final_result_and_never_changes_taken_dose():
    async def scenario():
        async with database() as conn:
            tid = await task(conn, ids=[101,102])
            await demo.begin(conn, tid, T0)
            await demo.sweep(T0 + timedelta(seconds=30))
            assert [s for s,_,_ in await stages(conn)] == [0,30]
            assert await conn.fetchval("SELECT intake_stats FROM intake WHERE intk_id=102") == "taken"
            meta = json.loads(await conn.fetchval("SELECT detail FROM reachy_task WHERE task_id=$1", tid))
            assert meta["demo_skipped_ids"] == [101]
    asyncio.run(scenario())


def test_medicine_wake_restores_only_auto_skipped_doses_and_rechecks_safety_once():
    async def scenario():
        async with database() as conn:
            tid = await task(conn, ids=[101,102])
            await demo.begin(conn, tid, T0)
            await demo.sweep(T0 + timedelta(seconds=30))
            made = str(uuid.uuid4())
            check, enqueue = AsyncMock(), AsyncMock(return_value=made)
            with patch.object(dose_safety,"check",check), patch.object(reachy_tasks,"enqueue_reachy_task",enqueue):
                assert await demo.resume(conn,1,"wake-1",T0 + timedelta(seconds=31)) == made
                assert await demo.resume(conn,1,"wake-2",T0 + timedelta(seconds=32)) is None
            assert check.await_args.args[1:] == (1,[101])
            assert enqueue.await_args.args[3:5] == ([101],"manual")
            assert enqueue.await_args.kwargs["detail"] == {"demo_resume":True,"demo_wake_request_id":"wake-1"}
            assert await conn.fetchval("SELECT intake_stats FROM intake WHERE intk_id=101") == "pending"
            assert await conn.fetchval("SELECT intake_stats FROM intake WHERE intk_id=102") == "taken"
    asyncio.run(scenario())


def test_safety_refusal_rolls_back_restoring_a_skipped_dose():
    async def scenario():
        async with database() as conn:
            tid = await task(conn)
            await demo.begin(conn, tid, T0)
            await demo.sweep(T0 + timedelta(seconds=30))
            with patch.object(dose_safety,"check",AsyncMock(side_effect=ValueError("safety refusal"))):
                with pytest.raises(ValueError,match="safety refusal"):
                    async with conn.transaction():
                        await demo.resume(conn,1,"wake-1",T0 + timedelta(seconds=31))
            assert await conn.fetchval("SELECT intake_stats FROM intake WHERE intk_id=101") == "skipped"
            assert json.loads(await conn.fetchval("SELECT detail FROM reachy_task WHERE task_id=$1",tid))["demo_waiting"]
    asyncio.run(scenario())


def test_new_press_supersedes_old_waiting_medicine_and_taken_dose_stays_taken():
    async def scenario():
        async with database() as conn:
            first = await task(conn)
            await demo.begin(conn,first,T0)
            await demo.sweep(T0 + timedelta(seconds=30))
            second = await task(conn, ids=[102])
            await demo.begin(conn,second,T0 + timedelta(seconds=35))
            assert not json.loads(await conn.fetchval("SELECT detail FROM reachy_task WHERE task_id=$1",first))["demo_waiting"]
            with patch.object(config,"REACHY_DEMO_MODE",False):
                await demo.sweep(T0 + timedelta(seconds=100))
                assert await demo.resume(conn,1,"wake") is None
            assert await conn.fetchval("SELECT intake_stats FROM intake WHERE intk_id=102") == "taken"
    asyncio.run(scenario())


@pytest.mark.parametrize("reason", ["manual", "upcoming", "missed_retry"])
def test_every_medicine_source_has_thirty_second_deadline_even_with_demo_off(reason):
    async def scenario():
        async with database() as conn:
            tid = await task(conn, ids=[101, 102])
            await conn.execute("UPDATE reachy_task SET reason=$2 WHERE task_id=$1", tid, reason)
            row = await conn.fetchrow("SELECT * FROM reachy_task WHERE task_id=$1", tid)
            with patch.object(config, "REACHY_DEMO_MODE", False):
                started = await demo.begin_search(conn, row, T0)
                await demo.begin_search(conn, started, T0 + timedelta(seconds=4))
                await demo.sweep(T0 + timedelta(seconds=29.99))
                assert await conn.fetchval("SELECT intake_stats FROM intake WHERE intk_id=101") == "pending"
                await demo.sweep(T0 + timedelta(seconds=30))
                await demo.sweep(T0 + timedelta(seconds=31))
                assert await conn.fetchval("SELECT intake_stats FROM intake WHERE intk_id=101") == "skipped"
                assert await conn.fetchval("SELECT intake_stats FROM intake WHERE intk_id=102") == "taken"
                assert [(s, r) for s, r, _ in await stages(conn)] == [(0, "patient-line"), (25, "guardian-line")]
    asyncio.run(scenario())


@pytest.mark.parametrize("demo_mode", [True, False])
def test_search_again_after_family_said_not_taken_gets_a_fresh_window(demo_mode):
    async def scenario():
        async with database() as conn:
            with patch.object(config, "REACHY_DEMO_MODE", demo_mode):
                tid = await task(conn)
                row = await conn.fetchrow("SELECT * FROM reachy_task WHERE task_id=$1", tid)
                await demo.begin_search(conn, row, T0)
                await conn.execute("UPDATE reachy_task SET status='in_progress' WHERE task_id=$1", tid)
                row = await conn.fetchrow("SELECT * FROM reachy_task WHERE task_id=$1", tid)
                await demo.patient_found(conn, row)
                # 4 Dec 2026, task 33ff5b58: family's "not taken" came 58 s in, and the visit ended at once as absent.
                await conn.execute("UPDATE reachy_task SET status='searching' WHERE task_id=$1", tid)
                row = await conn.fetchrow("SELECT * FROM reachy_task WHERE task_id=$1", tid)
                await demo.begin_search(conn, row, T0 + timedelta(seconds=58))
                await demo.sweep(T0 + timedelta(seconds=58.25))
                assert await conn.fetchval("SELECT status FROM reachy_task WHERE task_id=$1", tid) == "searching"
                assert await conn.fetchval("SELECT intake_stats FROM intake WHERE intk_id=101") == "pending"
                await demo.sweep(T0 + timedelta(seconds=88))
                assert await conn.fetchval("SELECT status FROM reachy_task WHERE task_id=$1", tid) == "not_found"
    asyncio.run(scenario())


def test_queued_time_does_not_consume_the_thirty_second_search_window():
    async def scenario():
        async with database() as conn:
            tid = await task(conn, status="queued")
            await demo.begin(conn, tid, T0)
            await demo.sweep(T0 + timedelta(seconds=60))
            assert await conn.fetchval("SELECT status FROM reachy_task WHERE task_id=$1", tid) == "queued"
            assert await stages(conn) == []  # no invitation before Reachy can start
            await conn.execute("UPDATE reachy_task SET status='searching' WHERE task_id=$1", tid)
            row = await conn.fetchrow("SELECT * FROM reachy_task WHERE task_id=$1", tid)
            await demo.begin_search(conn, row, T0 + timedelta(seconds=60))
            assert [(s, r) for s, r, _ in await stages(conn)] == [(0, "patient-line")]
            await demo.sweep(T0 + timedelta(seconds=89.99))
            assert await conn.fetchval("SELECT intake_stats FROM intake WHERE intk_id=101") == "pending"
            await demo.sweep(T0 + timedelta(seconds=90))
            assert await conn.fetchval("SELECT status FROM reachy_task WHERE task_id=$1", tid) == "not_found"
    asyncio.run(scenario())


def test_robot_absence_after_guardian_retry_can_finish_a_task_without_demo_metadata():
    async def scenario():
        async with database() as conn:
            tid = await task(conn, status="not_found", ids=[101, 102])
            await demo._put(conn, tid, {"reason": "medicine_patient_absent"})
            row = await conn.fetchrow("SELECT * FROM reachy_task WHERE task_id=$1", tid)
            await demo.expire(conn, row)
            assert await conn.fetchval("SELECT intake_stats FROM intake WHERE intk_id=101") == "skipped"
            assert await conn.fetchval("SELECT intake_stats FROM intake WHERE intk_id=102") == "taken"
            assert [(s, r) for s, r, _ in await stages(conn)] == [(30, "guardian-line")]
    asyncio.run(scenario())


def test_device_status_preserves_server_deadlines_and_wake_request_is_recoverable():
    async def scenario():
        from app.routers.api_device import WAKE_REQUEST_SQL
        async with database() as conn:
            tid = await task(conn)
            await demo._put(conn,tid,{"demo_search":{"started_at":T0.isoformat()},
                                      "demo_resume":True,"demo_wake_request_id":"same-request"})
            forged = json.dumps({"demo_search":None,"demo_resume":False,"wake":True,"reason":"robot note"})
            await conn.execute(
                f"UPDATE reachy_task SET detail=COALESCE(($2::jsonb {reachy_tasks.WAKE_KEYS_SQL}) || "
                f"{reachy_tasks.KEPT_DETAIL_SQL},detail) WHERE task_id=$1",tid,forged)
            meta = json.loads(await conn.fetchval("SELECT detail FROM reachy_task WHERE task_id=$1",tid))
            assert meta["demo_search"]["started_at"] == T0.isoformat()
            assert meta["demo_resume"] is True and "wake" not in meta
            assert await conn.fetchval(WAKE_REQUEST_SQL,1,"same-request") == tid
            assert await conn.fetchval(WAKE_REQUEST_SQL,2,"same-request") is None
    asyncio.run(scenario())
