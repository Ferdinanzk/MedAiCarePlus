"""One writer for existing doses, with opt-in PostgreSQL transition checks."""

import ast
import asyncio
import os
import re
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from app.services import dose_state


def _text(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(value.value if isinstance(value, ast.Constant) else "{}" for value in node.values)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = _text(node.left), _text(node.right)
        if left is not None or right is not None:
            return (left if left is not None else "{}") + (right if right is not None else "{}")


def _strings(node):
    text = _text(node)
    if text is not None:
        yield node.lineno, text
    else:
        for child in ast.iter_child_nodes(node):
            yield from _strings(child)


def _violations(source, filename):
    table = r'(?:"?public"?\s*\.\s*)?"?intake"?(?!\w)'
    end = r"(?=\bWHERE\b|\bFROM\b|;|$)"
    update = rf'\bUPDATE\s+{table}\s+(?:(?:AS\s+)?(?!SET\b)\w+\s+)?SET\b(.*?){end}'
    upsert = rf'\bINSERT\s+INTO\s+{table}[^;]*?\bON\s+CONFLICT\b[^;]*?\bDO\s+UPDATE\s+SET\b(.*?){end}'
    for line, sql in _strings(ast.parse(source)):
        for pattern in (update, upsert):
            for match in re.finditer(pattern, sql, re.I | re.S):
                columns = match.group(1)
                if not columns.strip() or "{}" in columns or re.search(r"\bintake_stats\b", columns, re.I):
                    yield f"{filename}:{line}: use dose_state.move to change dose status"


def test_only_dose_state_changes_existing_dose_status():
    root = Path(__file__).resolve().parents[1]
    failures = [failure for path in sorted((root / "app").rglob("*.py"))
                if path != root / "app/services/dose_state.py"
                for failure in _violations(path.read_text(encoding="utf-8-sig"), path.relative_to(root))]
    assert not failures, "\n".join(failures)


@pytest.mark.parametrize("source", [
    'q = ("UPDATE intake SET intake_"\n "stats = $1 WHERE intk_id=$2")',
    'q = "UPDATE intake SET " + "intake_stats = $1"',
    'q = f"UPDATE intake SET intake_stats = {status} WHERE intk_id={id}"',
    'q = f"UPDATE intake SET {columns} WHERE intk_id=$1"',
    'q = "UPDATE intake SET " + columns + " WHERE intk_id=$1"',
    'q = "UPDATE intake i SET intake_stats=$1 FROM medication m"',
    'q = "UPDATE intake AS i SET intake_stats=$1 WHERE i.intk_id=$2"',
    'q = "update intake set intake_stats=$1"',
    'q = "UPDATE intake SET WHERE intk_id=$1"',
    'q = "UPDATE intake SET "',
    'q = ("INSERT INTO intake (intk_id) VALUES (1) ON CONFLICT (intk_id) "\n'
    '     "DO UPDATE SET intake_stats = \'pending\'")',
    'q = "insert into intake values (1) on conflict do update set intake_stats=$1"',
])
def test_guard_catches_status_writes(source):
    assert list(_violations(source, "sample.py")) == [
        "sample.py:1: use dose_state.move to change dose status"]


@pytest.mark.parametrize("sql", [
    "UPDATE intake SET taken_notified = TRUE WHERE intake_stats = 'taken'",
    "UPDATE intake i SET taken_notified = TRUE FROM medication m WHERE i.intake_stats = 'taken'",
    "SELECT intake_stats FROM intake",
    "INSERT INTO intake (intake_stats) VALUES ('pending')",
    "INSERT INTO intake (intake_stats) VALUES ('pending') ON CONFLICT DO NOTHING",
    "INSERT INTO intake (intake_stats) VALUES ('pending') ON CONFLICT (intk_id) "
    "DO UPDATE SET taken_notified = FALSE WHERE intake.intake_stats = 'taken'",
    "UPDATE medication SET intake_stats = 'taken'",
])
def test_guard_allows_reads_new_doses_and_other_columns(sql):
    assert list(_violations(f"q = {sql!r}", "sample.py")) == []


# Independent expectations: reason -> allowed sources and targets.
RULES = {
    "missed": (("pending",), ("missed",)),
    "missed_silently": (("pending",), ("missed",)),
    "family_asked": (("pending", "missed"), ("pending_confirmation",)),
    "family_said_taken": (("pending_confirmation",), ("taken",)),
    "family_gave_back": (("pending_confirmation",), ("pending", "missed")),
    "camera_saw_it": (("pending", "missed"), ("taken",)),
    "camera_undone": (("taken",), ("pending", "missed")),
    "by_hand_taken": (("pending", "missed", "skipped"), ("taken",)),
    "by_hand_skipped": (("pending", "missed"), ("skipped",)),   # never from taken: an old page must not undo a record
    "by_hand_not_taken": (("pending", "missed", "skipped", "taken"), ("pending", "missed")),
    "name_call": (("pending", "missed", "skipped"), ("pending",)),
    "demo_reset": (("taken", "pending_confirmation", "skipped", "missed"), ("pending",)),
}
STATUSES = ("pending", "missed", "pending_confirmation", "taken", "skipped")
ASKED = datetime(2026, 12, 1, tzinfo=timezone.utc)
RECORDED = {
    "family_said_taken": {"actual_intake_time": ASKED, "units_taken": 2},
    "camera_saw_it": {"detection_confidence": .8, "detection_method": "auto", "emot_id": None, "units_taken": 2},
    "by_hand_taken": {"detection_method": "manual", "units_taken": 2},
}
CLEARED = dict(actual_intake_time=None, units_taken=None, detection_method=None,
               detection_confidence=None, taken_notified=False)
db_only = pytest.mark.skipif(os.getenv("RUN_DEMO_DB_TESTS") != "1", reason="isolated PostgreSQL check is opt-in")


@pytest.mark.parametrize("reason", RULES)
def test_bad_target_writes_nothing(reason):
    conn = AsyncMock()
    with pytest.raises(ValueError):
        asyncio.run(dose_state.move(conn, 7, [1], reason, to="invalid'"))
    if len(RULES[reason][1]) > 1:
        with pytest.raises(ValueError):
            asyncio.run(dose_state.move(conn, 7, [1], reason))
    conn.fetch.assert_not_called()


@asynccontextmanager
async def doses(status):
    import asyncpg

    conn = await asyncpg.connect(os.environ["DATABASE_URL"])
    tx = conn.transaction()
    await tx.start()
    try:
        ids, owners = [], []
        for _ in range(2):
            owner = await conn.fetchval(
                'INSERT INTO "user" (name, email, face_label) VALUES ($1,$2,$3) RETURNING u_id',
                "Dose state test", f"{uuid.uuid4()}@example.com", str(uuid.uuid4()))
            med = await conn.fetchval(
                "INSERT INTO medication (u_id, med_name, schedule_time, pill_prescribed) "
                "VALUES ($1, 'Test', '{}'::jsonb, 30) RETURNING med_id", owner)
            emotion = await conn.fetchval(
                "INSERT INTO emotion (u_id, emotion_type, emotion_score) VALUES ($1, 'Neutral', .5) RETURNING emot_id",
                owner)
            ids.append(await conn.fetchval(
                "INSERT INTO intake (u_id, med_id, intake_stats, actual_intake_time, units_taken, detection_method, "
                "detection_confidence, taken_notified, emot_id, notify_stats, reminder_sent, missed_reminders_sent) "
                "VALUES ($1,$2,$3,$4,1,'old',.5,TRUE,$5,'failed',TRUE,2) RETURNING intk_id",
                owner, med, status, ASKED, emotion))
            owners.append(owner)
        yield conn, owners[0], ids
    finally:
        await tx.rollback()
        await conn.close()


@db_only
@pytest.mark.parametrize("status", STATUSES)
@pytest.mark.parametrize("reason,target", [(r, t) for r, (_, targets) in RULES.items() for t in targets])
def test_moves_and_all_columns(reason, target, status):
    async def scenario():
        async with doses(status) as (conn, owner, ids):
            before = [dict(r) for r in await conn.fetch(
                "SELECT * FROM intake WHERE intk_id = ANY($1::int[]) ORDER BY intk_id", ids)]
            with pytest.raises(ValueError):
                await dose_state.move(conn, owner, ids, reason, to="invalid")
            assert [dict(r) for r in await conn.fetch(
                "SELECT * FROM intake WHERE intk_id = ANY($1::int[]) ORDER BY intk_id", ids)] == before
            recorded = RECORDED.get(reason, {})
            to = target if len(RULES[reason][1]) > 1 else None
            changed = await dose_state.move(conn, owner, ids, reason, to=to, **recorded)
            allowed = status in RULES[reason][0]
            assert changed == ([ids[0]] if allowed else [])
            expected = before[0].copy()
            if allowed:
                expected["intake_stats"] = target
                if reason == "missed":
                    expected["notify_stats"] = "sent"
                if reason in ("camera_undone", "by_hand_skipped", "by_hand_not_taken", "demo_reset"):
                    expected.update(CLEARED)
                if reason in ("camera_undone", "demo_reset"):
                    expected["emot_id"] = None
                if reason in ("camera_saw_it", "by_hand_taken"):
                    expected.update(actual_intake_time=await conn.fetchval("SELECT NOW()"), taken_notified=False)
                if reason in ("family_said_taken", "by_hand_taken"):
                    expected.update(detection_confidence=None, taken_notified=False)
                if reason == "family_said_taken":
                    expected["detection_method"] = "caregiver_confirmed"
                expected.update(recorded)
            after = [dict(r) for r in await conn.fetch(
                "SELECT * FROM intake WHERE intk_id = ANY($1::int[]) ORDER BY intk_id", ids)]
            assert after == [expected, before[1]]
    asyncio.run(scenario())


@db_only
@pytest.mark.parametrize("condition,allowed", [("FALSE", False), ("intake.units_taken = 1", True),
                                                ("intake.units_taken = 2", False)])
def test_only_if(condition, allowed):
    async def scenario():
        async with doses("pending") as (conn, owner, ids):
            changed = await dose_state.move(conn, owner, ids, "missed", only_if=condition)
            assert changed == ([ids[0]] if allowed else [])
            assert await conn.fetchval("SELECT intake_stats FROM intake WHERE intk_id=$1", ids[0]) == (
                "missed" if allowed else "pending")
            assert await conn.fetchval("SELECT intake_stats FROM intake WHERE intk_id=$1", ids[1]) == "pending"
    asyncio.run(scenario())
