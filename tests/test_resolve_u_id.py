"""Pin the shared lookup and the routers' distinct missing-user responses."""

import asyncio
from pathlib import Path
import re
import sys
import types

import pytest
from fastapi import HTTPException

_asyncpg_stub = types.ModuleType("asyncpg")
_asyncpg_stub.Pool = object
sys.modules.setdefault("asyncpg", _asyncpg_stub)

from app import dependencies
from app.routers import api_emotion, api_family, api_history, api_intake, api_medications


ROUTERS = (api_emotion, api_family, api_history, api_intake, api_medications)
QUERY = 'SELECT u_id FROM "user" WHERE supabase_id = $1 AND user_active = TRUE'


class Pool:
    def __init__(self, rows):
        self.rows = rows
        self.calls = []
        self.events = []

    def acquire(self):
        self.events.append("acquire")
        return self

    async def __aenter__(self):
        self.events.append("enter")
        return self

    async def __aexit__(self, *exc):
        self.events.append("exit")
        return False

    async def fetchval(self, query, sub):
        # Pin the actual SQL as well as simulating PostgreSQL's active/NULL filter.
        assert query == QUERY
        self.calls.append((query, sub))
        return next((row["u_id"] for row in self.rows
                     if sub is not None and row["sub"] == sub and row["active"]), None)


@pytest.mark.parametrize("router", ROUTERS)
@pytest.mark.parametrize("u_id", [42, 0, None])
def test_direct_user_id_never_gets_a_pool(monkeypatch, router, u_id):
    def forbidden():
        pytest.fail("A present u_id must not access the database")

    monkeypatch.setattr(dependencies, "get_pool", forbidden)
    assert router._get_u_id is dependencies.resolve_u_id
    assert asyncio.run(router._get_u_id({"u_id": u_id, "sub": "active"})) == u_id


@pytest.mark.parametrize("router", ROUTERS)
@pytest.mark.parametrize("user, expected", [
    ({"sub": "active"}, 42),
    ({"sub": "inactive"}, None),
    ({"sub": "absent"}, None),
    ({}, None),
])
def test_fallback_lookup(monkeypatch, router, user, expected):
    pool = Pool([{"sub": "active", "u_id": 42, "active": True},
                 {"sub": "inactive", "u_id": 43, "active": False},
                 {"sub": None, "u_id": 44, "active": True}])
    monkeypatch.setattr(dependencies, "get_pool", lambda: pool)
    assert asyncio.run(router._get_u_id(user)) == expected
    assert pool.calls == [(QUERY, user.get("sub"))]
    assert pool.events == ["acquire", "enter", "exit"]


@pytest.mark.parametrize("user", [{"sub": "inactive"}, {"sub": "absent"}, {}])
def test_routers_keep_missing_user_responses(monkeypatch, user):
    pool = Pool([{"sub": "inactive", "u_id": 43, "active": False}])
    monkeypatch.setattr(dependencies, "get_pool", lambda: pool)
    for endpoint in (api_emotion.emotion_history, api_family.list_contacts,
                     api_medications.today_medications, api_medications.list_medications):
        assert asyncio.run(endpoint(user=user)) == []

    for endpoint, kwargs, detail in (
        (api_emotion.log_emotion, {"payload": api_emotion.EmotionLogPayload(emotion_type="Happy")},
         "User not found"),
        (api_family.create_contact, {"payload": api_family.ContactPayload(name="Family")},
         "Local user not found. Please complete face registration first."),
        (api_family.delete_contact, {"contact_id": 1}, "User not found"),
        (api_intake.record_intake, {"payload": api_intake.RecordPayload(intk_id=1)}, "User not found"),
        (api_medications.create_medication, {"payload": api_medications.MedicationPayload(name="Medicine")},
         "Local user not found. Please link your account first."),
        (api_medications.renew, {"med_id": 1, "payload": api_medications.MedicationPayload(name="Medicine")},
         "not_found"),
        (api_medications.delete_medication, {"med_id": 1}, "User not found"),
    ):
        response = asyncio.run(endpoint(user=user, **kwargs))
        assert response.status_code == 404
        assert response.body == ('{"detail":"' + detail + '"}').encode()

    with pytest.raises(HTTPException) as caught:
        asyncio.run(api_history.get_emotion_history(user=user))
    assert caught.value.status_code == 401
    assert caught.value.detail == "User not found"


def test_user_id_lookup_has_one_owner():
    root = Path(__file__).resolve().parents[1]
    owner = root / "app/dependencies.py"
    # Allow case/spacing changes, including multiline SQL and spaces around '='.
    query = re.compile(
        r'SELECT\s+u_id\s+FROM\s+"user"\s+WHERE\s+supabase_id\s*=\s*\$1'
        r'\s+AND\s+user_active\s*=\s*TRUE\b', re.IGNORECASE,
    )
    duplicates = []
    for path in sorted((root / "app").rglob("*.py")):
        if path == owner:
            continue
        if query.search(path.read_text(encoding="utf-8-sig")):
            duplicates.append(str(path.relative_to(root)))
    assert not duplicates, "Use dependencies.resolve_u_id instead: " + ", ".join(duplicates)
