"""Stored summaries must match the pre-extraction assembly on both exit paths."""

import ast
import asyncio
import itertools
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.test_live_relay_chat import Clock, DEVICE, FakeRobot, LiveDB, live_session
from app.services.live_session import RATE


APP = Path(__file__).resolve().parents[1] / "app"


@pytest.mark.parametrize("ending", ["end", "fallback"])
@pytest.mark.parametrize("companion,warm,wake,gate,tools,errors", itertools.product([False, True], repeat=6))
@pytest.mark.parametrize("profile", ["empty", "dropped", "skipped", "both"])
def test_stored_live_summary_matches_old_assembly(monkeypatch, ending, companion, warm, wake, gate, tools,
                                                 errors, profile):
    async def scenario():
        db, robot = LiveDB(), FakeRobot()
        relay = live_session.LiveRelay(robot, dict(DEVICE), clock=Clock())
        relay.conversation_id = "summary-chat"
        db.conversations[relay.conversation_id] = {"ended_at": None}
        monkeypatch.setattr(live_session, "get_pool", lambda: db)
        relay.companion = companion
        relay._stretches = [{"usage_seconds": 2.5, "close_reason": "pause"}]
        relay._warm_counts = {"opened": int(warm), "used": 0, "dropped": int(warm)}
        relay._wake = {"case": "verified", "verified_at_seconds": 1.25} if wake else None
        relay._gate = SimpleNamespace(summary=lambda now: {"at": now, "decisions": {"name": 2}}) if gate else None
        relay._shadow = profile == "empty"
        relay._side = None if profile == "empty" else SimpleNamespace(dropped=7)
        relay._overhear = SimpleNamespace(summary=lambda: {"played": 2})
        relay.tools = object() if tools else None
        relay._input_rate_errors = 3 if errors else 0
        relay._injections_refused = 2 if profile == "skipped" else 0
        relay._audio_dropped = 12345 if profile in ("dropped", "both") else 0
        relay._audio_skipped = 54321 if profile in ("skipped", "both") else 0
        relay._backstop_runs = [{"kind": "lookup", "tool": "weather", "ok": True}] if profile == "skipped" else []
        usage = None if profile == "empty" else 42.125
        calls = []

        async def store_groups():
            calls.append("store")
            relay._patient_turns = 3

        async def close_live():
            calls.append("close")
            relay._close_reason = None if usage is None else "close_requested"
            relay._tool_sessions = [{"calls": [], "delegation_rejected": False}] if profile == "dropped" else []
            return usage

        async def process(conversation_id, u_id):
            calls.append("process")

        monkeypatch.setattr(relay, "_store_groups", store_groups)
        monkeypatch.setattr(relay, "_close_live", close_live)
        monkeypatch.setattr(live_session.after_chat, "process", process)
        reason = "goodbye" if ending == "end" else "error"
        if ending == "end":
            await relay._end_chat(reason, False)
            expected = _old_end(relay, usage, reason)
        else:
            await relay._fall_back(reason)
            expected = _old_fallback(relay, usage, reason)
        await asyncio.sleep(0)  # let the ending's post-chat task finish
        assert db.chat()["live"] == json.loads(json.dumps(expected))
        assert calls == (["store", "close", "process"] if ending == "end" else ["store", "close"])
        assert db.chat()["ended_at"] == ("now" if ending == "end" else None)
        assert robot.closed == 1000
        assert robot.json() == ([{"type": "end", "reason": reason, "risk": False}] if ending == "end" else
                                [{"type": "fallback", "reason": reason, "conversation_id": relay.conversation_id}])

    asyncio.run(scenario())


def test_live_warm_summary_has_one_owner():
    copies, owned = [], []
    for path in sorted(APP.rglob("*.py")):
        relative = path.relative_to(APP).as_posix()
        tree = ast.parse(path.read_text(encoding="utf-8-sig"), filename=relative)
        owner_nodes = set()
        if relative == "services/live_session.py":
            relay = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "LiveRelay")
            owner = next(node for node in relay.body if isinstance(node, ast.FunctionDef)
                         and node.name == "_live_summary")
            owner_nodes = set(ast.walk(owner))
        for node in ast.walk(tree):
            if (isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Load)
                    and isinstance(node.value, ast.Attribute) and node.value.attr == "_warm_counts"
                    and isinstance(node.value.value, ast.Name) and node.value.value.id == "self"
                    and isinstance(node.slice, ast.Constant) and node.slice.value == "opened"):
                (owned if node in owner_nodes else copies).append(f"{relative}:{node.lineno}")
    # Counter writes (including +=) are allowed; the summary's conditional read belongs here alone.
    assert len(owned) == 1, f"Expected one warm-summary read in LiveRelay._live_summary: {owned}"
    assert not copies, f"Use LiveRelay._live_summary: {copies}"


def _old_end(self, usage, reason):
    live = {"usage_seconds": usage, "close_reason": self._close_reason, "fallback_reason": None}
    if self.companion:
        live["stretches"] = self._stretches
        if self._warm_counts["opened"]:   # warm start: sessions opened while paused, taken by a stretch, dropped
            live["warm"] = dict(self._warm_counts)
    if self._gate is not None:
        live["attention"] = {**self._gate.summary(self.clock()), "shadow": self._shadow,
                             "listener": self._side is not None,
                             "dropped_frames": self._side.dropped if self._side is not None else 0,
                             "reactions": self._overhear.summary()}
    if self._wake is not None:
        live["wake"] = dict(self._wake)   # the wake call (services/wake.py): {case, verified_at_seconds}
    if self._input_rate_errors:
        live["input_rate_errors"] = self._input_rate_errors
    if self._injections_refused:
        live["injections_refused"] = self._injections_refused
    if self._audio_dropped or self._audio_skipped:
        live["audio_send"] = {"dropped_s": round(self._audio_dropped / 2 / RATE, 2),
                              "skipped_s": round(self._audio_skipped / 2 / RATE, 2)}
    if self.tools is not None or self._tool_sessions or self._backstop_runs:
        live["tools"] = {"sessions": list(self._tool_sessions), "backstop": list(self._backstop_runs)}
    return live


def _old_fallback(self, usage, reason):
    live = {"usage_seconds": usage, "close_reason": self._close_reason, "fallback_reason": reason,
            "live_patient_turns": self._patient_turns}
    if self.companion:
        live["stretches"] = self._stretches
        if self._warm_counts["opened"]:   # warm start: sessions opened while paused, taken by a stretch, dropped
            live["warm"] = dict(self._warm_counts)
    if self._gate is not None:
        live["attention"] = {**self._gate.summary(self.clock()), "shadow": self._shadow,
                             "listener": self._side is not None,
                             "dropped_frames": self._side.dropped if self._side is not None else 0,
                             "reactions": self._overhear.summary()}
    if self._wake is not None:
        live["wake"] = dict(self._wake)   # the wake call (services/wake.py): {case, verified_at_seconds}
    if self._input_rate_errors:
        live["input_rate_errors"] = self._input_rate_errors
    if self._injections_refused:
        live["injections_refused"] = self._injections_refused
    if self._audio_dropped or self._audio_skipped:
        live["audio_send"] = {"dropped_s": round(self._audio_dropped / 2 / RATE, 2),
                              "skipped_s": round(self._audio_skipped / 2 / RATE, 2)}
    if self.tools is not None or self._tool_sessions or self._backstop_runs:
        live["tools"] = {"sessions": list(self._tool_sessions), "backstop": list(self._backstop_runs)}
    return live


