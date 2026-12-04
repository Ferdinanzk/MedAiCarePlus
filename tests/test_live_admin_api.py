"""Admin control for the GPT-Live pre-reply safety pause."""
import json
import sys
import types

import pytest
from fastapi.testclient import TestClient

_asyncpg_stub = types.ModuleType("asyncpg")
_asyncpg_stub.Pool = object
sys.modules.setdefault("asyncpg", _asyncpg_stub)

from app import dependencies
from app.dependencies import get_consented_user
from app.main import app
from app.routers import api_live_admin
from app.services import live_reply_hold

ADMIN_ID, OTHER_ID = 7, 8


class Tx:
    async def __aenter__(self): return self
    async def __aexit__(self, *args): return False


class Conn:
    def __init__(self): self.logs = []; self.state = None
    def transaction(self): return Tx()
    async def fetchval(self, query, *args): return self.state
    async def execute(self, query, *args):
        if "INSERT INTO live_reply_hold_log" in query: self.logs.append(args)
        elif "DELETE FROM ops_state" in query: self.state = None
        elif "INSERT INTO ops_state" in query: self.state = args[1]


class Pool:
    def __init__(self, conn): self.conn = conn
    def acquire(self):
        conn = self.conn
        class Ctx:
            async def __aenter__(self): return conn
            async def __aexit__(self, *args): return False
        return Ctx()


@pytest.fixture
def env(monkeypatch):
    conn = Conn(); user = {"u_id": ADMIN_ID, "name": "Boss"}
    monkeypatch.setattr(api_live_admin, "get_pool", lambda: Pool(conn))
    monkeypatch.setattr(dependencies, "ADMIN_USER_IDS", frozenset({ADMIN_ID}))
    monkeypatch.setattr(live_reply_hold, "_hold", True)
    monkeypatch.setitem(app.dependency_overrides, get_consented_user, lambda: user)
    yield types.SimpleNamespace(conn=conn, user=user, client=TestClient(app))
    app.dependency_overrides.pop(get_consented_user, None)


def test_admin_can_switch_pause_off_and_back_on(env):
    assert env.client.get("/api/admin/live/hold").json() == {"hold": True}
    assert env.client.put("/api/admin/live/hold", json={"hold": False}).json() == {"hold": False}
    assert live_reply_hold.enabled() is False and json.loads(env.conn.state) == {"hold": False}
    assert env.client.put("/api/admin/live/hold", json={"hold": True}).json() == {"hold": True}
    assert live_reply_hold.enabled() is True and env.conn.state is None
    assert [row[0:2] for row in env.conn.logs] == [(False, ADMIN_ID), (True, ADMIN_ID)]


def test_non_admin_cannot_read_or_change_switch(env):
    env.user["u_id"] = OTHER_ID
    assert env.client.get("/api/admin/live/hold").status_code == 403
    assert env.client.put("/api/admin/live/hold", json={"hold": False}).status_code == 403
    assert live_reply_hold.enabled() is True and env.conn.logs == []


@pytest.mark.parametrize("body", [{}, {"hold": 1}, {"hold": "false"}, {"hold": False, "extra": 1}])
def test_hold_body_is_boolean_and_strict(env, body):
    assert env.client.put("/api/admin/live/hold", json=body).status_code == 422
    assert live_reply_hold.enabled() is True and env.conn.logs == []


def test_startup_loader_defaults_on_and_restores_off(env):
    import asyncio
    asyncio.run(live_reply_hold.load(env.conn))
    assert live_reply_hold.enabled() is True
    env.conn.state = json.dumps({"hold": False})
    asyncio.run(live_reply_hold.load(env.conn))
    assert live_reply_hold.enabled() is False
