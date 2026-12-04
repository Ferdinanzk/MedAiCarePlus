"""Read-only dated memory recall for GPT-Live, with consent and failures kept safe."""

import asyncio
import sys
import types

_asyncpg_stub = types.ModuleType("asyncpg")
_asyncpg_stub.Pool = object
sys.modules.setdefault("asyncpg", _asyncpg_stub)

from app.services import gpt_live_config, memory, memory_graph, tool_registry
from app.services.tool_registry import ToolRegistry
from tests.test_tool_registry import Robot, backend


def _registry(monkeypatch, *, consent=True, memory_enabled=True, recall=None):
    async def state(_u_id):
        return {"consent": consent}

    monkeypatch.setattr(tool_registry.consent_service, "get_state", state)
    monkeypatch.setattr(memory, "consent_current", lambda _state: consent)
    if recall is not None:
        monkeypatch.setattr(memory_graph, "recall", recall)
    care, _ = backend(memory_enabled=memory_enabled)
    return ToolRegistry(Robot(), care)


def test_recall_memory_requires_current_chat_consent(monkeypatch):
    async def run():
        registry = _registry(monkeypatch, consent=False)
        return await registry.execute("recall_memory", {"query": "女兒會不會回來"})

    result = asyncio.run(run())
    assert result["result"] == {"available": False, "reason": "memory_off"}


def test_recall_memory_returns_dated_notes(monkeypatch):
    notes = [{"kind": "plan", "subject": "女兒", "text": "女兒週末不會回來看我", "said_on": "11/18",
              "first_said_on": "11/18", "mentions": 1, "event_date": None, "earlier": []}]
    calls = []

    async def recall(conn, u_id, query, *, limit=5):
        calls.append((u_id, query, limit))
        return notes

    async def run():
        registry = _registry(monkeypatch, recall=recall)
        return await registry.execute("recall_memory", {"query": "女兒會不會回來"})

    result = asyncio.run(run())
    assert result["result"] == {"available": True, "notes": notes}
    assert calls == [(7, "女兒會不會回來", 5)]


def test_recall_memory_failure_is_safe(monkeypatch):
    async def recall(*_args, **_kwargs):
        raise RuntimeError("private note must not escape")

    async def run():
        registry = _registry(monkeypatch, recall=recall)
        return await registry.execute("recall_memory", {"query": "女兒"})

    result = asyncio.run(run())
    assert result["result"] == {"available": False, "reason": "unavailable"}
    assert "private note" not in str(result)


def test_recall_memory_times_out_safely(monkeypatch):
    async def recall(*_args, **_kwargs):
        await asyncio.sleep(10)

    async def run():
        registry = _registry(monkeypatch, recall=recall)
        return await registry.execute("recall_memory", {"query": "女兒"})

    result = asyncio.run(run())
    assert result["result"] == {"available": False, "reason": "unavailable"}


def test_recall_memory_schema_requires_query():
    schema = next(item for item in gpt_live_config.TOOLS_SCHEMA if item["name"] == "recall_memory")
    assert list(schema["parameters"]["properties"]) == ["query"]
    assert schema["parameters"]["required"] == ["query"]
    assert schema["parameters"]["additionalProperties"] is False
