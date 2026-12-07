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


def _registry(monkeypatch, *, consent=True, recall=None):
    async def state(_u_id):
        return {"consent": consent}

    monkeypatch.setattr(tool_registry.consent_service, "get_state", state)
    monkeypatch.setattr(memory, "consent_current", lambda _state: consent)
    if recall is not None:
        monkeypatch.setattr(memory_graph, "recall", recall)
    care, _ = backend()
    return ToolRegistry(Robot(), care)


def test_recall_memory_requires_current_chat_consent(monkeypatch):
    async def run():
        registry = _registry(monkeypatch, consent=False)
        return await registry.execute("recall_memory", {"query": "女兒會不會回來"})

    result = asyncio.run(run())
    assert result["result"] == {"available": False, "reason": "memory_off",
                                "tell_patient": memory.OFF_TELL_PATIENT["zh-TW"]}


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


def test_all_memory_tools_follow_current_consent_in_both_languages(monkeypatch):
    async def run(language):
        enabled = False
        async def state(_u_id):
            return {"enabled": enabled}
        async def recall(*args, **kwargs):
            return []
        async def store(*args):
            return 1
        monkeypatch.setattr(tool_registry.consent_service, "get_state", state)
        monkeypatch.setattr(memory, "consent_current", lambda state: state["enabled"])
        monkeypatch.setattr(memory_graph, "recall", recall)
        monkeypatch.setattr(memory, "store_facts", store)
        monkeypatch.setattr(memory, "validate_fact", lambda *args, **kwargs: {
            "kind": "like", "subject": "tea", "text": "Likes tea", "event_date": None})
        care, _ = backend()
        care.language = language
        for enabled in (False, True, False):
            answers = [await care.remember("Likes tea", "preference"),
                       await care.get_patient_memory("tea"), await care.recall_memory("tea")]
            if enabled:
                assert answers[0]["stored"] is True
                assert answers[1:] == [{"available": True, "notes": []}] * 2
            else:
                for answer in answers:
                    assert answer["reason"] == "memory_off"
                    assert answer["tell_patient"] == memory.OFF_TELL_PATIENT[language]

    for language in ("zh-TW", "en"):
        asyncio.run(run(language))


def test_get_patient_memory_hides_rejected_chat_notes(monkeypatch):
    from tests.test_memory import _ReadConn, _fact

    hidden = _fact("person", "daughter_question", "女兒會不會回來")
    visible = _fact("person", "daughter", "女兒在高雄當老師", source="patient")
    assert not memory.in_use(hidden) and memory.in_use(visible)

    class Conn(_ReadConn):
        async def fetch(self, query, *args):
            if "kind <> 'name' ORDER BY created_at DESC" in query:
                return self.facts
            return await super().fetch(query, *args)

    async def run():
        async def state(_u_id):
            return {}
        monkeypatch.setattr(tool_registry.consent_service, "get_state", state)
        monkeypatch.setattr(memory, "consent_current", lambda state: True)
        care, _ = backend(conn=Conn([hidden, visible]))
        answer = await care.get_patient_memory("女兒")
        assert answer == await care.recall_memory("女兒")
        assert answer["available"] is True
        assert [note["text"] for note in answer["notes"]] == [visible["text"]]
        assert all(not note["earlier"] for note in answer["notes"])

    asyncio.run(run())
