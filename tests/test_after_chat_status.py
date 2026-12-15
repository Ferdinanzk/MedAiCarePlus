"""What the demo booth waits for before a visitor reset (Codex review of 8 Dec 2026): after_chat.unfinished_for counts
the chats the sweep may still give post-chat work (memory notes included), through the owner's UNFINISHED_SQL, and
GET /api/conversations/after-chat answers it for the signed-in patient."""

import asyncio
import os
import sys
import types

import pytest
from fastapi.testclient import TestClient

_asyncpg_stub = types.ModuleType("asyncpg")
_asyncpg_stub.Pool = object
sys.modules.setdefault("asyncpg", _asyncpg_stub)
sys.path.insert(0, os.path.dirname(__file__))

from app import config  # noqa: E402
from app.config import PUBLIC_PORT  # noqa: E402
from app.dependencies import get_current_user  # noqa: E402
from app.routers import api_conversations  # noqa: E402
from app.services import after_chat, consent_service  # noqa: E402

CURRENT = {"granted": True, "terms_version": config.TERMS_VERSION}


class Conn:
    def __init__(self, count=2):
        self.calls, self.count = [], count

    async def fetchval(self, query, *args):
        self.calls.append((query, args))
        return self.count


def test_unfinished_for_counts_what_the_sweep_still_retries_with_the_owners_rule():
    conn = Conn()
    assert asyncio.run(after_chat.unfinished_for(conn, 36)) == 2
    ((query, args),) = conn.calls
    assert after_chat.UNFINISHED_SQL in query                       # pending, or failed with attempts left
    assert "u_id = $2" in query and "ended_at > NOW() - make_interval(days => $3)" in query   # the sweep's window
    assert args == (after_chat.MAX_ATTEMPTS, 36, after_chat.RETRY_DAYS)


@pytest.fixture
def client(monkeypatch):
    from app.main import app
    conn = Conn(count=1)

    class Pool:
        def acquire(self):
            class _Acquire:
                async def __aenter__(self):
                    return conn

                async def __aexit__(self, *args):
                    return False
            return _Acquire()

    async def get_state(u_id):
        return {"core": CURRENT}

    monkeypatch.setattr(app, "dependency_overrides", {get_current_user: lambda: {"u_id": 36, "name": "訪客"}})
    monkeypatch.setattr(api_conversations, "get_pool", lambda: Pool())
    monkeypatch.setattr(consent_service, "get_state", get_state)
    return types.SimpleNamespace(conn=conn, http=TestClient(app, base_url=f"http://testserver:{PUBLIC_PORT}"))


def test_the_route_answers_the_signed_in_patients_count_and_is_not_taken_as_a_conversation_id(client):
    answer = client.http.get("/api/conversations/after-chat")
    assert (answer.status_code, answer.json()) == (200, {"unfinished": 1})
    ((_, args),) = client.conn.calls
    assert args[1] == 36
