"""The relay gives paused speakers time to finish; resumed speech preserves unheard replies."""

import ast
import asyncio
from pathlib import Path

import pytest

from app import config
from app.services import live_barge_in, live_held_reply, live_session
from tests.test_live_mood import SAD_WORDS, _texts, notes  # noqa: F401
from tests.test_live_relay_chat import (LOUD, _begin, _live, _over, _pcm, _reachy, _said, _settle,
                                        _sound, _step, world)  # noqa: F401


@pytest.fixture(autouse=True)
def hold_on(monkeypatch):
    monkeypatch.setattr(live_session.live_reply_hold, "_hold", True)
    monkeypatch.setattr(config, "LIVE_ENERGY_GATE", "shadow")


async def _end(world, running):
    world.robot.inbox.put_nowait({"type": "end", "reason": "stopped"})
    await _over(world, running)


async def _onset(world):
    world.robot.inbox.put_nowait({"type": "speech"})
    await _settle()


def test_the_whole_reply_plays_after_its_safety_hold_while_the_talk_goes_on(world):
    async def scenario():
        relay, running = await _begin(world)
        relay._features = {live_barge_in.FEATURE}
        await _live(world, _said("我跟你說喔"), _reachy("你說。"), _sound())
        segment = relay._segment
        await _step(world, relay, 0.4)
        await _onset(world)
        assert not segment.dropped and segment.queue
        await _live(world, _said("我昨天去看醫生"), _sound())
        await _step(world, relay, live_session.HOLD_SECONDS - 0.4 - .01)
        assert world.robot.audio() == [] and relay._segment is segment
        await relay._on_robot_message({"type": "speech_state", "speaking": True})   # no quiet at all
        await _step(world, relay, .02)
        assert world.robot.audio() == [_pcm(LOUD), _pcm(LOUD)]
        await _end(world, running)
        assert "held_dropped" not in world.db.chat()["live"]
    asyncio.run(scenario())


def test_no_onset_releases_even_a_short_reply_at_the_chosen_hold(world):
    async def scenario():
        assert live_session.HOLD_SECONDS == 1.2   # the owner's measured decision
        relay, running = await _begin(world)
        await _live(world, _said("今天出門了"), _sound())
        onset = world.clock.now
        await _step(world, relay, live_session.HOLD_SECONDS - 0.01)
        assert world.robot.audio() == [] and relay._segment is not None
        world.clock.now = onset + live_session.HOLD_SECONDS
        await _step(world, relay)
        assert world.robot.audio() == [_pcm(LOUD)]
        await _end(world, running)
        assert "held_dropped" not in world.db.chat()["live"]

    asyncio.run(scenario())


@pytest.mark.parametrize("enabled", [True, False])
def test_a_released_reply_is_never_dropped_even_with_the_switch_off(world, monkeypatch, enabled):
    async def scenario():
        monkeypatch.setattr(live_session.live_reply_hold, "_hold", enabled)
        relay, running = await _begin(world)
        await _live(world, _said("今天出門了"), _sound())
        if enabled:
            await _step(world, relay, 0.5)
            await _live(world, _sound())
            await _step(world, relay, 0.5)
            await _live(world, _sound())
            await _step(world, relay, live_session.HOLD_SECONDS - 1.0)
        assert world.robot.audio()   # off: the first frame was forwarded immediately
        segment = relay._segment
        assert segment.released_at is not None
        await _onset(world)
        assert relay._segment is segment and not segment.dropped
        before = len(world.robot.audio())
        await _live(world, _sound())
        assert len(world.robot.audio()) == before + 1
        await _end(world, running)
        assert "held_dropped" not in world.db.chat()["live"]

    asyncio.run(scenario())


def test_an_onset_rejected_by_the_energy_gate_does_not_drop(world, monkeypatch):
    async def scenario():
        relay, running = await _begin(world)
        await _live(world, _said("今天出門了"), _sound())
        monkeypatch.setattr(config, "LIVE_ENERGY_GATE", "on")
        monkeypatch.setattr(relay, "_onset_energy", lambda now: {"loud": False, "floor": None})
        await _onset(world)
        assert not relay._segment.dropped
        await _step(world, relay, live_session.HOLD_SECONDS)
        assert world.robot.audio() == [_pcm(LOUD)]
        await _end(world, running)

    asyncio.run(scenario())


def test_screening_expiry_uses_the_same_drop_and_rearms_the_patient(world):
    async def scenario():
        relay, running = await _begin(world)
        await _live(world, _said("今天出門了"), _reachy("嗯。"), _sound())
        patient, segment = relay._patient, relay._segment
        relay._hit_at = world.clock.now
        relay._heard_at = world.clock.now + 10   # keep screening pending while this sound ends
        await _step(world, relay, live_session.TAIL_SECONDS + 0.1)
        assert segment.dropped and not segment.queue and relay._segment is None
        assert relay._patient is patient and patient.reply_onset is None and relay._armed
        assert world.robot.audio() == []
        relay._hit_at = None
        await _end(world, running)
        assert "held_dropped" not in world.db.chat()["live"]   # counts resumed-speech drops only

    asyncio.run(scenario())


def test_held_reply_drop_has_one_owner():
    root = Path(__file__).resolve().parents[1]
    owners = []
    for path in (root / "app").rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8-sig"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant) and node.value.value is None:
                if any(isinstance(target, ast.Attribute) and target.attr == "reply_onset" for target in node.targets):
                    owners.append(path.relative_to(root).as_posix())
    assert owners == ["app/services/live_held_reply.py"]
    tree = ast.parse((root / "app/services/live_session.py").read_text(encoding="utf-8"))
    callers = {node.name for node in ast.walk(tree) if isinstance(node, ast.AsyncFunctionDef)
               and any(isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
                       and isinstance(call.func.value, ast.Name) and call.func.value.id == "live_held_reply"
                       and call.func.attr == "drop" for call in ast.walk(node))}
    assert callers == {"_tick"}


def test_a_preserved_reply_keeps_a_late_mood_note_until_played_end(world, notes):
    async def scenario():
        relay, running = await _begin(world)
        relay.face = lambda u_id, since=None: None
        await _live(world, _said("我跟你說喔"), _sound())
        await _onset(world)
        await _live(world, _said("我今天很難過"))
        assert notes == [] and relay._mood_held is not None
        await _step(world, relay, live_barge_in.TURN_QUIET_SECONDS - .01)
        assert notes == [] and world.robot.audio() == []
        await _step(world, relay, .02)
        assert world.robot.audio()
        assert _texts(notes) == [SAD_WORDS] and relay._mood_held is None
        await _end(world, running)
    asyncio.run(scenario())


def test_negotiated_barge_in_cuts_audio_and_keeps_the_late_transcript_marked(world):
    async def scenario():
        relay, running = await _begin(world)
        relay._features = {live_barge_in.FEATURE}
        await _live(world, _said("我跟你說喔"), _reachy("你說。"), _sound())
        await _step(world, relay, live_session.HOLD_SECONDS)
        # The short segment ended at release, but its queued robot audio still plays.
        await relay._on_robot_message({"type": "playing"})
        await _onset(world)
        assert world.robot.json('flush')[-1]['reason'] == live_barge_in.FEATURE
        assert relay._reply_metrics['cut'] and relay._barge.owed
        await relay._on_robot_message({"type": "idle"})
        await _end(world, running)
        cut = [t for t in world.db.turns if t['text'] == "你說。"]
        assert len(cut) == 1 and cut[0]['metrics']['live']['cut']
    asyncio.run(scenario())


def test_replacement_does_not_close_the_new_patient_screening_group(world):
    async def scenario():
        relay, running = await _begin(world)
        relay._features = {live_barge_in.FEATURE}
        await _live(world, _said("今天出門了"), _reachy("你說。"), _sound())
        await _step(world, relay, live_session.HOLD_SECONDS)
        await relay._on_robot_message({"type": "playing"})
        await _onset(world)
        await relay._on_robot_message({"type": "idle"})
        # A current utterance may contain a risk phrase across fragments. Storing
        # the old cut reply must not close this group just because new output arrives.
        patient = relay._patient
        await _live(world, _reachy("我在聽"))
        assert relay._patient is patient
        assert relay._reachy.text == "我在聽"
        old = [t for t in world.db.turns if t['text'] == "你說。"]
        assert len(old) == 1 and old[0]['metrics']['live']['cut']
        await _end(world, running)
    asyncio.run(scenario())
