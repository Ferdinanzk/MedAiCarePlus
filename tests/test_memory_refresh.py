"""Memory notes edited on the web reach a live chat that runs now (services/memory_refresh.py, LiveRelay.use_memory;
the user, 8 Dec 2026: "after editing a memory it should automatically renew xiaoci's memory ... so xiaoci can
remember"). The live-chat cases use tests/test_live_companion.py's warm world (a real LiveRelay, fake GPT-Live)."""

import asyncio
import types

import pytest

from app import config
from app.routers import api_device
from app.services import consent_service, live_session, memory, memory_refresh
from tests.test_live_companion import OPENING_TURN, _note, _speak, _start, companion, warm  # noqa: F401 (fixtures)
from tests.test_live_relay_chat import _live, _over, _sound, _step, world  # noqa: F401 (world is a fixture)
from tests.test_live_safety import safe  # noqa: F401 (a fixture)

MEMORY_ON = {"granted": True, "terms_version": config.TERMS_VERSION}
NEW_NOTE = live_session.MEMORY_NOTE["zh-TW"].format(block="NEW BLOCK")


# ── memory_refresh.changed: which chat, and with what ───────────────────────────────────────────────────────────────

class _Relay:
    def __init__(self, uses=True):
        self.uses_memory, self.language, self.followup_memory_id, self.blocks = uses, "en", "f-1", []
        self.memory_lock = asyncio.Lock()

    def use_memory(self, block):
        self.blocks.append(block)


class _Pool:
    def acquire(self):
        class _Conn:
            async def __aenter__(self):
                return "conn"

            async def __aexit__(self, *args):
                return False
        return _Conn()


@pytest.fixture
def refresh(monkeypatch):
    built, state = [], {"consent": True}

    async def build_block(conn, u_id, language, followup, today):
        built.append((u_id, language, followup))
        return f"BLOCK {u_id}"

    async def get_state(u_id):
        return {"memory": state["consent"]}

    monkeypatch.setattr(memory_refresh, "get_pool", lambda: _Pool())
    monkeypatch.setattr(memory, "build_block", build_block)
    monkeypatch.setattr(consent_service, "get_state", get_state)
    monkeypatch.setattr(memory, "consent_current", lambda current: current["memory"])
    monkeypatch.setattr(api_device, "_live_chats", {})
    return types.SimpleNamespace(built=built, state=state)


def test_a_running_live_chat_gets_the_notes_built_as_its_start_built_them(refresh):
    relay = api_device._live_chats[7] = _Relay()
    asyncio.run(memory_refresh.changed(7))
    assert refresh.built == [(7, "en", "f-1")] and relay.blocks == ["BLOCK 7"]   # its language, its follow-up


@pytest.mark.parametrize("case", ["no_chat", "memory_off_chat", "consent_withdrawn"])
def test_nothing_is_built_or_sent_without_a_chat_that_uses_memory_now(refresh, case):
    relay = _Relay(uses=case != "memory_off_chat")
    if case != "no_chat":
        api_device._live_chats[7] = relay
    refresh.state["consent"] = case != "consent_withdrawn"
    asyncio.run(memory_refresh.changed(7))
    assert relay.blocks == [] and refresh.built == []


def test_a_failed_read_never_reaches_the_edit(refresh, monkeypatch):
    relay = api_device._live_chats[7] = _Relay()

    async def broken(*args):
        raise RuntimeError("database gone")

    monkeypatch.setattr(memory, "build_block", broken)
    asyncio.run(memory_refresh.changed(7))   # no exception: the edit was already stored
    assert relay.blocks == []


# ── LiveRelay.use_memory: the warm session, later stretches and the running stretch ─────────────────────────────────

def test_the_warm_session_is_replaced_and_the_next_stretch_starts_with_the_new_notes(warm):
    async def scenario():
        warm.consent["conversation_memory"] = dict(MEMORY_ON)
        relay, running = await _start(warm)
        (first,) = warm.clients
        assert first.args[3] == _note([OPENING_TURN], "MEMORY BLOCK")
        relay.use_memory("NEW BLOCK")
        await _step(warm, relay)
        assert len(warm.clients) == 2 and first.closes == 1               # the old one dropped, a new one opened
        assert warm.clients[1].args[3] == _note([OPENING_TURN], "NEW BLOCK")
        await _speak(warm)
        assert relay.client is warm.clients[1]                             # the stretch takes the new one
        warm.robot.inbox.put_nowait({"type": "end", "reason": "stopped"})
        await _over(warm, running)

    asyncio.run(scenario())


def test_a_running_stretch_is_told_the_new_notes_once_gpt_live_is_silent(warm):
    async def scenario():
        warm.consent["conversation_memory"] = dict(MEMORY_ON)
        relay, running = await _start(warm)
        await _speak(warm)
        client = relay.client
        assert relay._phase == "running" and client.notes == []
        await _live(warm, _sound())                                        # GPT-Live is answering
        assert relay._segment is not None
        relay.use_memory("NEW BLOCK")
        for _ in range(3):
            await asyncio.sleep(0)
        assert client.notes == []                                          # held: a note mid-answer cuts it off
        await _step(warm, relay, max(live_session.HOLD_SECONDS, live_session.TAIL_SECONDS) + 0.1)
        assert relay._segment is None and client.notes == [NEW_NOTE]       # its sound ended: told once
        warm.robot.inbox.put_nowait({"type": "end", "reason": "stopped"})
        await _over(warm, running)

    asyncio.run(scenario())


def test_a_chat_that_started_without_memory_never_gets_notes(warm):
    async def scenario():
        relay, running = await _start(warm)                               # memory consent off: the off line
        (first,) = warm.clients
        assert not relay.uses_memory
        relay.use_memory("NEW BLOCK")
        await _step(warm, relay)
        assert warm.clients == [first] and first.closes == 0 and relay._live_args[2] == memory.OFF_LINE["zh-TW"]
        warm.robot.inbox.put_nowait({"type": "end", "reason": "stopped"})
        await _over(warm, running)

    asyncio.run(scenario())


def test_two_edits_close_together_leave_the_chat_with_the_later_notes(refresh, monkeypatch):
    """Codex review of 8 Dec 2026: an earlier refresh whose read stalled must never hand over its older notes after
    a later one (memory_lock: one build and hand-over at a time)."""
    relay = api_device._live_chats[7] = _Relay()
    db = {"version": 1}
    gate = asyncio.Event()

    async def build_block(conn, u_id, language, followup, today):
        seen = db["version"]           # the notes as they are when this refresh reads them
        if seen == 1:
            await gate.wait()          # the first refresh stalls after its read
        return f"v{seen}"

    monkeypatch.setattr(memory, "build_block", build_block)

    async def scenario():
        first = asyncio.create_task(memory_refresh.changed(7))
        await asyncio.sleep(0)
        db["version"] = 2              # a second edit is stored
        second = asyncio.create_task(memory_refresh.changed(7))
        await asyncio.sleep(0)
        gate.set()
        await asyncio.gather(first, second)

    asyncio.run(scenario())
    assert relay.blocks[-1] == "v2"


def test_an_edit_during_the_warm_takeover_never_hands_the_stretch_a_discarded_session(warm):
    """Codex review of 8 Dec 2026: use_memory can drop the warm session while a starting stretch waits for its
    watcher to stop; the stretch then connects itself instead of taking over a session being closed."""
    async def scenario():
        warm.consent["conversation_memory"] = dict(MEMORY_ON)
        relay, running = await _start(warm)
        (first,) = warm.clients
        session = relay._warm

        async def watcher():           # an edit lands exactly while the takeover stops this watcher
            try:
                await asyncio.sleep(3600)
            except asyncio.CancelledError:
                relay.use_memory("NEW BLOCK")
                raise

        session.watcher.cancel()
        session.watcher = asyncio.create_task(watcher())
        await asyncio.sleep(0)
        await _speak(warm)
        await _step(warm, relay)
        assert relay.client is not first and relay.client is warm.clients[-1]   # a fresh connect
        assert warm.clients[-1].args[3] == _note([OPENING_TURN], "NEW BLOCK")     # with the new notes
        warm.robot.inbox.put_nowait({"type": "end", "reason": "stopped"})
        await _over(warm, running)
        assert first.closes == 1

    asyncio.run(scenario())
