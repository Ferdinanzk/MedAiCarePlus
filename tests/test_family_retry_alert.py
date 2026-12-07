"""Task-ending family help uses the durable outbox and the existing contact policy."""

import json
from pathlib import Path

import pytest

from test_reachy_tasks import DEVICE, db, enqueue, run
from app.services import family_call, family_retry_alert, line_pause, outbox, reachy_tasks
from app.services.outbox import enqueue_to_contacts as real_enqueue_to_contacts


@pytest.fixture
def alerts(db, monkeypatch):
    rows = {}
    fetch, fetchval = db.fetch, db.fetchval
    contacts = [
        {"id": 1, "line_id": "U-family", "verified": True, "notify_missed": True, "relationship": "family"},
        {"id": 2, "line_id": "U-unverified", "verified": False, "notify_missed": True, "relationship": "family"},
        {"id": 3, "line_id": "U-opted-out", "verified": True, "notify_missed": False, "relationship": "family"},
        {"id": 4, "line_id": "U-patient", "verified": True, "notify_missed": True, "relationship": "user"},
        {"id": 5, "line_id": None, "verified": True, "notify_missed": True, "relationship": "family"},
    ]

    async def fetch_alert(query, *args):
        if "FROM family_contacts" in query:
            assert args == (7,)
            assert "verified = TRUE" in query and "notify_missed = TRUE" in query
            assert "line_id IS NOT NULL" in query and "relationship IS DISTINCT FROM 'user'" in query
            return [c for c in contacts if c["verified"] and c["notify_missed"]
                    and c["line_id"] is not None and c["relationship"] != "user"]
        return await fetch(query, *args)

    async def insert_alert(query, *args):
        if "INSERT INTO notification_outbox" in query:
            assert db.depth > 0
            assert "ON CONFLICT (dedupe_key) DO NOTHING" in query
            if args[0] in rows:
                return None
            rows[args[0]] = args
            return len(rows)
        return await fetchval(query, *args)

    monkeypatch.setattr(db, "fetch", fetch_alert)
    monkeypatch.setattr(db, "fetchval", insert_alert)
    monkeypatch.setattr(outbox, "enqueue_to_contacts", real_enqueue_to_contacts)
    monkeypatch.setattr(family_call, "after_visit_soon", lambda *args: None)
    monkeypatch.setitem(line_pause._state, "paused", True)
    return rows


def started(db):
    task_id = enqueue(db, intk_ids=(101, 102))
    run(reachy_tasks.lease_next(7, DEVICE, 0))
    for status in ("searching", "in_progress"):
        run(reachy_tasks.set_status(7, DEVICE, task_id, status, None))
    return task_id


@pytest.mark.parametrize("outcomes,names", [
    ({"101": "retry_limit", "102": "taken"}, "Metformin"),
    ({"family": "retry_limit"}, "Metformin、Aspirin"),
    ({"101": "retry_limit", "102": "retry_limit"}, "Metformin、Aspirin"),
])
def test_completed_retry_limit_enqueues_once(db, alerts, outcomes, names):
    task_id = started(db)
    detail = {"outcomes": outcomes}
    for _ in range(2):
        assert run(reachy_tasks.set_status(7, DEVICE, task_id, "completed", detail))["status"] == "completed"
    assert len(alerts) == 1
    key, u_id, contact_id, line_id, kind, priority, payload = next(iter(alerts.values()))
    assert (key, u_id, contact_id, line_id, kind, priority) == (
        f"family_retry_limit:{task_id}:1", 7, 1, "U-family", "missed_alert", 1)
    assert not line_pause.blocks(kind)
    assert json.loads(payload)["messages"] == [{"type": "text", "text": (
        f"Pearl的藥（{names}）家人回覆還沒吃，小慈已請Pearl再吃藥。"
        "小慈剛剛跟Pearl說會請家人來幫忙，請您協助Pearl吃藥。")}]
    # The durable key also protects a repeated owner invocation, independently of the status short circuit.
    async def repeat():
        async with db.transaction():
            assert await family_retry_alert.enqueue(db, db.by_id(task_id), detail) == 0
    run(repeat())
    assert len(alerts) == 1


@pytest.mark.parametrize("outcomes", [{}, {"101": "family_denied"}, {"family": "confirmed"},
                                      {"999": "retry_limit"}, None, []])
def test_other_outcomes_enqueue_nothing(db, alerts, outcomes):
    task_id = started(db)
    run(reachy_tasks.set_status(7, DEVICE, task_id, "completed", {"outcomes": outcomes}))
    assert alerts == {}


@pytest.mark.parametrize("core", [None, {"granted": False}, {"granted": True, "terms_version": "old"}])
def test_retry_limit_requires_current_core_consent(db, alerts, core):
    task_id = started(db)
    db.consent[7] = {"core": core} if core else {}
    run(reachy_tasks.set_status(7, DEVICE, task_id, "completed", {"outcomes": {"family": "retry_limit"}}))
    assert alerts == {}


def test_family_retry_alert_has_one_owner():
    root = Path(__file__).resolve().parents[1]
    owners = [p.relative_to(root).as_posix() for p in (root / "app").rglob("*.py")
              if "family_retry_limit:" in p.read_text(encoding="utf-8")
              or "家人回覆還沒吃，小慈已請" in p.read_text(encoding="utf-8")]
    assert owners == ["app/services/family_retry_alert.py"]
