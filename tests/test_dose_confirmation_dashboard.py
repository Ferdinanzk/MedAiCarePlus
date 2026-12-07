import copy
import datetime
import uuid

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from test_dose_confirmation import FakeDB, FakePool, SLOT, create, run
from app.dependencies import get_consented_user
from app.routers import api_medications
from app.services import dose_confirmation, outbox, schedule


class DashboardDB(FakeDB):
    """Extend the confirmation fake only for the dashboard lookup and report flag."""

    async def fetchval(self, query, *args):
        if query.startswith("SELECT confirmation_id FROM dose_confirmation"):
            assert self.snapshots  # lookup, resolution and flag share a transaction
            assert "u_id = $1 AND resolution IS NULL" in query
            assert "$2 = ANY(intk_ids) ORDER BY created_at DESC LIMIT 1" in query
            u_id, intk_id = args
            rows = [row for row in self.confirmations.values()
                    if row["u_id"] == u_id and row["resolution"] is None and intk_id in row["intk_ids"]]
            return uuid.UUID(max(rows, key=lambda row: row["created_at"])["confirmation_id"]) if rows else None
        return await super().fetchval(query, *args)

    async def execute(self, query, *args):
        if query.startswith("UPDATE intake SET taken_notified=TRUE"):
            assert len(self.snapshots) == 1  # resolve's savepoint ended, outer transaction is still open
            for intk_id in args[0]:
                assert self.intakes[intk_id]["intake_stats"] == "taken"
                self.intakes[intk_id]["taken_notified"] = True
            return "UPDATE"
        return await super().execute(query, *args)


@pytest.fixture
def db(monkeypatch):
    monkeypatch.setattr(schedule, "current_time", lambda: SLOT)
    return DashboardDB()


def forbid_replies(monkeypatch):
    async def unexpected(*args, **kwargs):
        pytest.fail("dashboard answer must not enqueue a LINE reply or taken report")

    monkeypatch.setattr(dose_confirmation, "_enqueue_replies", unexpected)
    monkeypatch.setattr(outbox, "enqueue", unexpected)


def test_taken_records_all_request_doses_and_suppresses_line(db, monkeypatch):
    confirmation_id = create(db)
    queued = copy.deepcopy(db.outbox)
    forbid_replies(monkeypatch)

    result = run(dose_confirmation.answer_on_dashboard(db, 7, 100, "taken"))

    assert result == {"status": "resolved", "resolution": "confirmed", "u_id": 7,
                      "intk_ids": [100, 101], "stock_empty": [101], "not_due": [], "refused": [],
                      "confirmation_id": confirmation_id}
    for intk_id in (100, 101):
        assert db.intakes[intk_id]["intake_stats"] == "taken"
        assert db.intakes[intk_id]["taken_notified"] is True
        assert db.intakes[intk_id]["actual_intake_time"] == SLOT
    assert db.meds[40]["pills_remaining"] == 4
    assert db.meds[41]["pills_remaining"] == 0
    assert db.confirmations[confirmation_id]["resolved_by"] is None
    assert db.outbox == [{**row, "status": "cancelled", "last_error": "confirmation_closed"} for row in queued]


def test_not_taken_restores_previous_status_without_line(db, monkeypatch):
    confirmation_id = create(db)
    queued = copy.deepcopy(db.outbox)
    forbid_replies(monkeypatch)

    result = run(dose_confirmation.answer_on_dashboard(db, 7, 100, "not_taken"))

    assert result["resolution"] == "denied"
    assert result["intk_ids"] == [100, 101]
    assert result["confirmation_id"] == confirmation_id
    assert db.confirmations[confirmation_id]["resolved_by"] is None
    assert db.intakes[100]["intake_stats"] == "pending"
    assert db.intakes[101]["intake_stats"] == "missed"
    assert not db.intakes[100].get("taken_notified")
    assert not db.intakes[101].get("taken_notified")
    assert db.meds[40]["pills_remaining"] == 5
    assert db.outbox == [{**row, "status": "cancelled", "last_error": "confirmation_closed"} for row in queued]


def test_no_open_request(db):
    before = copy.deepcopy(db.state())
    assert run(dose_confirmation.answer_on_dashboard(db, 7, 100, "taken")) == {"status": "not_found"}
    assert db.state() == before


def test_another_patients_request_is_not_found(db):
    create(db, intk_ids=(103,), u_id=8)
    before = copy.deepcopy(db.state())
    assert run(dose_confirmation.answer_on_dashboard(db, 7, 103, "taken")) == {"status": "not_found"}
    assert db.state() == before


def test_closed_request_is_not_found(db):
    create(db)
    run(dose_confirmation.answer_on_dashboard(db, 7, 100, "not_taken"))
    before = copy.deepcopy(db.state())
    assert run(dose_confirmation.answer_on_dashboard(db, 7, 100, "taken")) == {"status": "not_found"}
    assert db.state() == before


def test_answer_race_returns_already_resolved(db, monkeypatch):
    confirmation_id = create(db)
    resolve = dose_confirmation.resolve

    async def another_answer(conn, found_id, contact_id, answer):
        await resolve(conn, found_id, 1, "not_taken")
        return await resolve(conn, found_id, contact_id, answer)

    monkeypatch.setattr(dose_confirmation, "resolve", another_answer)
    result = run(dose_confirmation.answer_on_dashboard(db, 7, 100, "taken"))
    assert result == {"status": "already_resolved", "resolution": "denied", "resolved_by": 1,
                      "confirmation_id": confirmation_id}
    assert not db.intakes[100].get("taken_notified")
    assert db.meds[40]["pills_remaining"] == 5


def test_notification_flag_failure_rolls_back_answer_and_stock(db, monkeypatch):
    create(db)
    before = copy.deepcopy(db.state())
    execute = db.execute

    async def fail_flag(query, *args):
        if query.startswith("UPDATE intake SET taken_notified=TRUE"):
            raise RuntimeError("flag update failed")
        return await execute(query, *args)

    monkeypatch.setattr(db, "execute", fail_flag)
    with pytest.raises(RuntimeError, match="flag update failed"):
        run(dose_confirmation.answer_on_dashboard(db, 7, 100, "taken"))
    assert db.state() == before
    assert db.snapshots == []


def test_refusal_preserves_double_dose_safety_alert(db):
    create(db, intk_ids=(100,))
    db.intakes[102]["actual_intake_time"] = SLOT - datetime.timedelta(minutes=5)
    queued = len(db.outbox)

    result = run(dose_confirmation.answer_on_dashboard(db, 7, 100, "taken"))

    assert result["resolution"] == "expired"
    assert result["intk_ids"] == []
    assert result["refused"] == [{"intk_id": 100, "detail": "dose_too_soon"}]
    assert db.intakes[100]["intake_stats"] == "pending"
    assert not db.intakes[100].get("taken_notified")
    assert db.meds[40]["pills_remaining"] == 5
    assert db.outbox[queued:]
    assert {row["kind"] for row in db.outbox[queued:]} == {"double_dose_alert"}


@pytest.fixture
def client(db, monkeypatch):
    app = FastAPI()
    app.include_router(api_medications.router)
    app.dependency_overrides[get_consented_user] = lambda: {"u_id": 7}
    monkeypatch.setattr(api_medications, "get_pool", lambda: FakePool(db))
    with TestClient(app) as client:
        yield client


@pytest.mark.parametrize("answer,resolution", [("taken", "confirmed"), ("not_taken", "denied")])
def test_route_resolved(client, db, answer, resolution):
    create(db, intk_ids=(100,))
    response = client.post("/api/medications/intake/100/confirm", json={"answer": answer})
    assert response.status_code == 200
    assert response.json() == {"resolution": resolution, "intk_ids": [100], "refused": [],
                               "not_due": [], "stock_empty": []}


def test_route_not_found(client):
    response = client.post("/api/medications/intake/100/confirm", json={"answer": "taken"})
    assert response.status_code == 404
    assert response.json() == {"detail": "no_open_confirmation"}


def test_route_already_resolved(client, monkeypatch):
    async def already_resolved(conn, u_id, intk_id, answer):
        assert (u_id, intk_id, answer) == (7, 100, "taken")
        return {"status": "already_resolved", "resolution": "denied", "resolved_by": 1}

    monkeypatch.setattr(dose_confirmation, "answer_on_dashboard", already_resolved)
    response = client.post("/api/medications/intake/100/confirm", json={"answer": "taken"})
    assert response.status_code == 409
    assert response.json() == {"detail": "already_answered"}


@pytest.mark.parametrize("payload", [{}, {"answer": "yes"}, {"answer": None},
                                    {"answer": "taken", "u_id": 8}])
def test_route_rejects_invalid_body(client, db, payload):
    create(db)
    before = copy.deepcopy(db.state())
    response = client.post("/api/medications/intake/100/confirm", json=payload)
    assert response.status_code == 422
    assert db.state() == before
