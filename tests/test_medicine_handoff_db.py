"""Native voice-to-medicine handoff against isolated PostgreSQL temporary tables.

Run alone with RUN_MEDICINE_HANDOFF_DB_TESTS=1 in an app container. Every queried
table is shadowed; no real dose, device, conversation or LINE outbox can change.
"""
import asyncio
import os
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import pytest

if os.getenv("RUN_MEDICINE_HANDOFF_DB_TESTS") != "1":
    pytest.skip("isolated PostgreSQL check is opt-in", allow_module_level=True)

from app import config
from app.services import consent_service, demo_medicine, reachy_tasks, voice_lines
from app.services.tool_registry import ServerCareBackend

pytestmark = pytest.mark.skipif(os.getenv("RUN_MEDICINE_HANDOFF_DB_TESTS") != "1",
                                reason="isolated PostgreSQL check is opt-in")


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
        # Copy column types only. Remove inherited NOT NULL/defaults on TEMP
        # columns so synthetic fixtures cannot consume a production sequence.
        for table in ("medication", "intake", "reachy_task", "reachy_device", "notification_settings",
                      "conversation", "dose_confirmation", "notification_outbox", "user", "family_contacts"):
            await conn.execute(f'CREATE TEMP TABLE "{table}" (LIKE public."{table}")')
            columns = await conn.fetch("SELECT attname FROM pg_attribute WHERE attrelid = $1::regclass "
                                       "AND attnum > 0 AND NOT attisdropped", f'pg_temp."{table}"')
            for column in columns:
                quoted = column["attname"].replace('"', '""')
                await conn.execute(f'ALTER TABLE pg_temp."{table}" ALTER COLUMN "{quoted}" DROP NOT NULL')
        await conn.execute("ALTER TABLE reachy_task ALTER COLUMN status SET DEFAULT 'queued', "
                           "ALTER COLUMN attempt SET DEFAULT 1, ALTER COLUMN detail SET DEFAULT '{}'::jsonb, "
                           "ALTER COLUMN created_at SET DEFAULT NOW()")
        await conn.execute("CREATE UNIQUE INDEX handoff_open_slot ON reachy_task(u_id,slot_time) "
                           "WHERE status IN ('queued','leased','searching','in_progress')")
        now = datetime.now(timezone.utc)
        await conn.execute("INSERT INTO medication(med_id,u_id,med_name,is_active,schedule_time) "
                           "VALUES(11,7,'Acetal 500mg',TRUE,'{}')")
        await conn.execute("INSERT INTO intake(intk_id,u_id,med_id,intake_stats,intake_time_stamp) "
                           "VALUES(101,7,11,'pending',$1)", now - timedelta(minutes=1))
        await conn.execute("INSERT INTO reachy_device(device_id,u_id) VALUES($1,7)", uuid.uuid4())
        consent = {scope: {"granted": True, "terms_version": config.TERMS_VERSION}
                   for scope in ("core", "robot_camera")}
        with patch.object(consent_service, "fetch_state", AsyncMock(return_value=consent)), \
                patch.object(voice_lines, "render_ahead_for_patient"), patch.object(config, "REACHY_DEMO_MODE", True):
            yield conn, ServerCareBackend(7, str(uuid.uuid4()), None, "zh-TW",
                                         pool=lambda: Pool(conn), native_medication_visit=True)
    finally:
        await conn.close()


def test_voice_request_queues_once_and_heartbeat_sees_native_medicine():
    async def run():
        async with database() as (conn, backend):
            first = await backend.start_pill_intake_detection(medication_name="Acetal")
            second = await backend.start_pill_intake_detection(medication_name="Acetal")
            assert first["state"] == "medicine_visit_queued" and first["task_id"] == second["task_id"]
            assert await conn.fetchval("SELECT count(*) FROM reachy_task") == 1
            assert await reachy_tasks.task_due(conn, 7)
            task = await conn.fetchrow("SELECT * FROM reachy_task")
            assert demo_medicine.detail(task)["demo_search"]["active"] is False
            assert await conn.fetchval("SELECT intake_stats FROM intake WHERE intk_id=101") == "pending"
            assert await conn.fetchval("SELECT count(*) FROM notification_outbox") == 0
    asyncio.run(run())


def test_request_from_held_dose_chat_releases_and_requeues_for_native_medicine():
    async def run():
        async with database() as (conn, backend):
            first = await backend.start_pill_intake_detection()
            backend.task_id = first["task_id"]
            await conn.execute("UPDATE reachy_task SET status='in_progress'")
            result = await backend.start_pill_intake_detection()
            assert result["state"] == "medicine_visit_queued" and await reachy_tasks.task_due(conn, 7)
            held = await conn.fetchrow("SELECT * FROM reachy_task")
            await conn.execute("UPDATE reachy_task SET status='completed'")
            await reachy_tasks._queue_retry_due(conn, held, {})
            assert await conn.fetchval("SELECT count(*) FROM reachy_task WHERE status='queued'") == 1
            assert await reachy_tasks.task_due(conn, 7)
            assert await conn.fetchval("SELECT count(*) FROM notification_outbox") == 0
    asyncio.run(run())


@pytest.mark.parametrize("status", ["taken", "pending_confirmation", "skipped"])
def test_closed_and_family_pending_doses_never_create_a_native_task(status):
    async def run():
        async with database() as (conn, backend):
            await conn.execute("UPDATE intake SET intake_stats=$1", status)
            result = await backend.start_pill_intake_detection(medication_name="Acetal")
            assert result["state"] == "not_started" and result["status"] == status
            assert await conn.fetchval("SELECT count(*) FROM reachy_task") == 0
            assert await conn.fetchval("SELECT intake_stats FROM intake") == status
            assert await conn.fetchval("SELECT count(*) FROM notification_outbox") == 0
    asyncio.run(run())
