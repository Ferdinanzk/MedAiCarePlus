"""One visit entry point, with independent old-caller timings checked on opt-in PostgreSQL."""

import ast
import asyncio
import os
import re
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest

from app.services import visits


def _violations(source, filename):
    name = Path(filename).name
    for node in ast.walk(ast.parse(source)):
        used = getattr(node, "id", getattr(node, "attr", node.name if isinstance(node, ast.alias) else None))
        sql = isinstance(node, ast.Constant) and re.search(r"\bINSERT\s+INTO\s+reachy_task\b", str(node.value), re.I)
        if ((used == "enqueue_reachy_task" and name != "visits.py")
                or ((used == "_enqueue" or sql) and name != "reachy_tasks.py")):
            yield f"{filename}:{node.lineno}: use visits.send to queue a visit"


def test_only_visits_sends_visits():
    root = Path(__file__).resolve().parents[1]
    failures = [failure for path in sorted((root / "app").rglob("*.py"))
                for failure in _violations(path.read_text(encoding="utf-8-sig"), path.relative_to(root))]
    assert not failures, "\n".join(failures)


@pytest.mark.parametrize("source,filename,blocked", [
    ("reachy_tasks.enqueue_reachy_task()", "sample.py", True),
    ("send = reachy_tasks.enqueue_reachy_task", "sample.py", True),
    ("from app.services.reachy_tasks import enqueue_reachy_task as send", "sample.py", True),
    ("reachy_tasks._enqueue()", "sample.py", True),
    ('q = f"INSERT INTO reachy_task VALUES ({value})"', "sample.py", True),
    ("enqueue_reachy_task()", "reachy_tasks.py", True),
    ("async def enqueue_reachy_task(): _enqueue()", "reachy_tasks.py", False),
    ("reachy_tasks.enqueue_reachy_task()", "visits.py", False),
    ('def send(): """Through enqueue_reachy_task."""', "sample.py", False),
])
def test_guard(source, filename, blocked):
    assert bool(list(_violations(source, filename))) is blocked


NOW = datetime(2026, 12, 1, 8, tzinfo=timezone.utc)
SLOT = NOW + timedelta(minutes=5)
# Old callers' literal (slot_time, expires_at, not_before) offsets in seconds from NOW.
# Columns: defaults (10 minutes, 3 retries), custom (7, 2), then now one hour later with defaults.
# The earlier visit expires at +45, +26, +61 minutes respectively; absence retries wait 10 seconds.
# These expectations deliberately do not read VISITS or use its timing helpers.
ROWS = {
    "dose_soon": ("upcoming", (300, 2700, None), (300, 1560, None), (300, 2700, None)),
    "dose_late": ("missed_retry", (300, 2700, None), (300, 1560, None), (300, 2700, None)),
    "use_reachy": ("manual", (300, 2700, None), (300, 1560, None), (300, 4500, None)),
    "demo_dose": ("manual", (300, 2700, None), (300, 1560, None), (300, 4500, None)),
    "agreed_in_chat": ("manual", (300, 2700, None), (300, 1560, None), (300, 4500, None)),
    "after_chat": ("missed_retry", (300, 2700, None), (300, 1560, None), (300, 3660, None)),
    "nobody_found": ("upcoming", (300, 2700, 10), (300, 1560, 10), (300, 4510, 3610)),
    "name_call": ("manual", (0, 900, None), (0, 900, None), (3600, 4500, None)),
    "family_said_no": ("missed_retry", (300, 2700, None), (300, 1560, None), (300, 4500, None)),
    "not_eaten": ("missed_retry", (1200, 2700, 1200), (1200, 2100, 1200), (4800, 5700, 4800)),
    "talk_now": ("checkin", (0, 900, None), (0, 900, None), (3600, 4500, None)),
    "reminder": ("checkin", (0, 900, None), (0, 900, None), (3600, 4500, None)),
    "wake_call": ("checkin", (0, 120, None), (0, 120, None), (3600, 3720, None)),
}


def test_every_visit_has_independent_expectations():
    assert ROWS.keys() == visits.VISITS.keys()


@asynccontextmanager
async def patient(settings):
    import asyncpg

    conn = await asyncpg.connect(os.environ["DATABASE_URL"])
    tx = conn.transaction()
    await tx.start()
    try:
        owner = await conn.fetchval(
            'INSERT INTO "user" (name, email, face_label) VALUES ($1,$2,$3) RETURNING u_id',
            "Visits test", f"{uuid.uuid4()}@example.com", str(uuid.uuid4()))
        await conn.execute("INSERT INTO reachy_device (device_id, u_id, token_hash) VALUES ($1,$2,$3)",
                           uuid.uuid4(), owner, uuid.uuid4().hex + uuid.uuid4().hex)
        if settings is not None:
            await conn.execute(
                "INSERT INTO notification_settings (u_id, remind_after_minutes, remind_after_retries) "
                "VALUES ($1,$2,$3)",
                owner, *settings)
        med = await conn.fetchval(
            "INSERT INTO medication (u_id, med_name, schedule_time, pill_prescribed) "
            "VALUES ($1, 'Test', '{}'::jsonb, 30) RETURNING med_id", owner)
        dose = await conn.fetchval(
            "INSERT INTO intake (u_id, med_id, intake_time_stamp, intake_stats) "
            "VALUES ($1,$2,$3,'pending') RETURNING intk_id", owner, med, SLOT)
        yield conn, owner, dose
    finally:
        await tx.rollback()
        await conn.close()


@pytest.mark.skipif(os.getenv("RUN_DEMO_DB_TESTS") != "1", reason="isolated PostgreSQL check is opt-in")
@pytest.mark.parametrize("why", ROWS)
@pytest.mark.parametrize("settings,elapsed,column,earlier", [
    pytest.param(None, 0, 1, 2700, id="missing-settings-defaults"),
    pytest.param((10, 3), 0, 1, 2700, id="defaults"),
    pytest.param((7, 2), 0, 2, 1560, id="custom"),
    pytest.param((10, 3), 3600, 3, 3660, id="fifteen-minutes-outlast-reminders"),
])
def test_task_rows(monkeypatch, why, settings, elapsed, column, earlier):
    from app import config
    from app.services import consent_service, voice_lines

    consent = {scope: {"granted": True, "terms_version": config.TERMS_VERSION}
               for scope in ("core", "robot_camera")}
    monkeypatch.setattr(consent_service, "fetch_state", AsyncMock(return_value=consent))
    render = Mock()
    monkeypatch.setattr(voice_lines, "render_ahead_for_patient", render)

    async def scenario():
        async with patient(settings) as (conn, owner, dose):
            ids = [] if why in ("talk_now", "reminder", "wake_call") else [dose]
            until = NOW + timedelta(seconds=earlier) if why in ("after_chat", "nobody_found") else None
            task_id = await visits.send(conn, owner, why, ids, now=NOW + timedelta(seconds=elapsed), slot=SLOT,
                                        seconds=10, until=until)
            assert task_id is not None
            row = await conn.fetchrow(
                "SELECT reason, slot_time, expires_at, not_before, intk_ids FROM reachy_task WHERE task_id=$1::uuid",
                task_id)
            times = tuple(NOW + timedelta(seconds=value) if value is not None else None for value in ROWS[why][column])
            assert tuple(row.values()) == (ROWS[why][0], *times, ids)
            render.assert_called_once_with(owner)
    asyncio.run(scenario())
