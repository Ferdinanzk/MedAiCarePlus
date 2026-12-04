"""Short listening clips in 小慈's live voice (1 Dec 2026): real utterance detector, fake clock and robot.
No synthesis or mood model is awaited, and the clips must leave the chat's turns and timers alone."""

import asyncio
import logging
import sys
import types
from types import SimpleNamespace

import pytest

_asyncpg_stub = types.ModuleType("asyncpg")
_asyncpg_stub.Pool = object
sys.modules.setdefault("asyncpg", _asyncpg_stub)

from app.services import ai_settings, attention, conversation, live_session, voice_lines
from tests.test_live_companion import _speak, _start, cold_start, companion  # noqa: F401
from tests.test_live_relay_chat import DEVICE, _over, _pcm, _settle, world  # noqa: F401
from tests.test_live_safety import safe  # noqa: F401


class Coin:
    def __init__(self, value=0.9, pick=0):
        self.value, self.pick, self.calls = value, pick, 0

    def random(self):
        self.calls += 1
        return self.value

    def choice(self, choices):
        return choices[self.pick % len(choices)]


@pytest.fixture
def listening(world, monkeypatch):
    monkeypatch.setattr(ai_settings, "live_target", lambda: ai_settings.LiveTarget("sk-test", "gpt-live-1", "marin"))
    relay = live_session.LiveRelay(world.robot, DEVICE, clock=world.clock, voice=None,
                                   face=lambda u_id, since=None: None, rng=Coin())
    relay.companion = relay._reaction_clips = True
    relay._phase, relay.client = "running", object()
    return relay


async def _frames(w, relay, level, seconds):
    for _ in range(round(seconds * 50)):
        w.clock.now = round(w.clock.now + 0.02, 6)
        relay._hear(_pcm(level, 20))
        await asyncio.sleep(0)
    await _settle()


async def _talk(w, relay, words="", seconds=1.2):
    await _frames(w, relay, 20, 0.1)  # room floor
    await _frames(w, relay, 3000, seconds)
    if words:
        relay._patient = live_session._Group(first=relay._reaction_start, last=w.clock(), text=words)


def _reactions(w):
    return [m for m in w.robot.json("say") if m.get("reason") == "react"]


@pytest.mark.parametrize("words, face, laugh, expected", [
    ("", None, True, "react_haha"),
    ("我今天很開心", None, False, "react_hehe"),
    ("", "happy", False, "react_hehe"),
    ("我今天很難過", "happy", True, "react_mm"),
    ("我很擔心", None, False, "react_mm"),
    ("", "sad", True, "react_mm"),
    ("", "fear", False, "react_mm"),
    ("今天天氣怎麼樣", None, False, "react_mmhm"),
])
def test_reaction_at_quiet_end_uses_this_turns_mood(listening, world, words, face, laugh, expected, caplog):
    async def scenario():
        relay = listening
        if face:
            relay.face = lambda u_id, since=None: {"top": face, "confidence": 0.9}
        await _talk(world, relay, words)
        if laugh:
            relay._gate = SimpleNamespace(state=attention.ENGAGED)
            await relay._on_side_segment({"kind": "segment", "text": "", "event": "Laughter", "side": False,
                                          "start": relay._reaction_start, "end": world.clock()}, world.clock())
        end = world.clock()
        await _frames(world, relay, 20, 0.38)
        assert _reactions(world) == []
        await _frames(world, relay, 20, 0.02)
        (message,) = _reactions(world)
        assert world.clock() - end == pytest.approx(0.4)
        text = voice_lines.line_text(expected, "zh-TW")
        assert message == {"type": "say", "reason": "react", "speech_text": conversation.speech_text(text, "zh-TW"),
                           "clip": {"id": expected, "key": voice_lines.key_for(expected, text, "zh-TW", "marin")}}
        logs = [r.getMessage() for r in caplog.records if r.getMessage().startswith("live reaction ")]
        assert len(logs) == 1 and expected in logs[0] and text not in logs[0]

    with caplog.at_level(logging.INFO):
        asyncio.run(scenario())


@pytest.mark.parametrize("words, pick, expected", [("我很開心", 1, "react_wow"), ("", 1, "react_oh"),
                                                  ("", 2, "react_yes")])
def test_other_mood_variants(listening, world, words, pick, expected):
    async def scenario():
        listening._reaction_rng.pick = pick
        await _talk(world, listening, words)
        await _frames(world, listening, 20, 0.4)
        assert _reactions(world)[0]["clip"]["id"] == expected
    asyncio.run(scenario())


@pytest.mark.parametrize("kind, fresh, expected", [("sad", True, "react_mm"), ("happy", True, "react_haha"),
                                                   ("sad", False, "react_mmhm"), ("happy", False, "react_mmhm")])
def test_only_an_available_voice_reading_from_this_turn_counts(listening, world, monkeypatch, kind, fresh, expected):
    async def scenario():
        await _talk(world, listening)
        # Happy voice is supported if a reliable threshold becomes available; today's model only reports sadness.
        from app.services import voice_emotion
        monkeypatch.setattr(voice_emotion, "VOICE_MIN", {"sad": 0.35, "happy": 0.8})
        listening._voice_last = {"probs": {kind: 0.95}, "top": kind, "confidence": 0.95,
                                "at": world.clock() if fresh else listening._reaction_start - 1}
        await _frames(world, listening, 20, 0.4)
        assert _reactions(world)[0]["clip"]["id"] == expected
    asyncio.run(scenario())


def test_previous_turns_words_and_laughter_do_not_choose_this_turns_clip(listening, world):
    async def scenario():
        listening._patient = live_session._Group(first=world.clock() - 10, last=world.clock() - 8, text="我很難過")
        listening._reaction_laugh_at = world.clock() - 8
        await _talk(world, listening)
        await _frames(world, listening, 20, 0.4)
        assert _reactions(world)[0]["clip"]["id"] == "react_mmhm"
    asyncio.run(scenario())


def test_side_speech_stays_disqualified_if_the_gate_engages_before_its_end(listening, world):
    async def scenario():
        listening._gate = SimpleNamespace(state=attention.SIDE)
        await _talk(world, listening)
        listening._gate.state = attention.ENGAGED
        await _frames(world, listening, 20, 0.4)
        assert not _reactions(world)
    asyncio.run(scenario())


@pytest.mark.parametrize("guard", ["hold", "risk", "cut_off", "judging", "goodbye", "grace", "medicine",
                                   "paused", "pausing", "starting", "side", "earlier_side", "confirming",
                                   "suppressed", "praise", "ending", "fallback", "wrapping", "no_client",
                                   "no_target", "old_robot", "off", "own_line", "playing"])
def test_no_reaction_behind_any_guard(listening, world, monkeypatch, guard):
    async def scenario():
        relay = listening
        await _talk(world, relay)
        if guard == "hold":
            relay._hit_at = world.clock()
        elif guard == "risk":
            relay._risk = object()
        elif guard in ("cut_off", "goodbye", "wrapping"):
            setattr(relay, "_" + guard, True)
        elif guard == "judging":
            relay._judging_cut_off = True
        elif guard == "grace":
            relay._goodbye_end_at = world.clock() + 1
        elif guard == "medicine":
            relay._claim = object()  # real medicine_busy() path
        elif guard in ("paused", "pausing", "starting"):
            relay._phase = guard
        elif guard == "side":
            relay._gate = SimpleNamespace(state=attention.SIDE)
        elif guard == "earlier_side":
            relay._reaction_side = True
            relay._gate = SimpleNamespace(state=attention.ENGAGED)
        elif guard == "confirming":
            relay._confirming = {}
        elif guard == "suppressed":
            relay._suppress_until = world.clock() + 6
        elif guard == "praise":
            relay._praise_cut_at = world.clock()
        elif guard in ("ending", "fallback"):
            relay._finish("end" if guard == "ending" else "fallback", "stopped")
        elif guard == "no_client":
            relay.client = None
        elif guard == "no_target":
            monkeypatch.setattr(ai_settings, "live_target", lambda: None)
        elif guard == "old_robot":
            relay._reaction_clips = False
        elif guard == "off":
            monkeypatch.setattr(live_session, "LIVE_REACTIONS", False)
        elif guard == "own_line":
            relay._speaking_until = world.clock() + 2
        elif guard == "playing":
            relay._robot_playing = True
        await _frames(world, relay, 20, 0.4)
        assert _reactions(world) == []
    asyncio.run(scenario())


@pytest.mark.parametrize("held", [True, False])
def test_no_reaction_once_gpt_live_sound_has_started_even_if_it_has_ended(listening, world, held):
    async def scenario():
        await _talk(world, listening)
        listening._armed = held
        await listening._on_audio(_pcm(3000))
        assert listening._segment is not None and listening._reaction_answered
        # The reply's onset disqualifies the whole turn, even after its segment/echo have gone.
        listening._segment = None
        listening._echo_until = 0
        await _frames(world, listening, 20, 0.4)
        assert _reactions(world) == []
    asyncio.run(scenario())


@pytest.mark.parametrize("words", ["我不想活了", "再見"])
def test_risky_or_goodbye_words_skip_before_the_decision(listening, world, words):
    async def scenario():
        await _talk(world, listening, words)
        await _frames(world, listening, 20, 0.4)
        assert _reactions(world) == []
    asyncio.run(scenario())


def test_coin_gets_only_one_chance_per_turn_even_after_long_speech(listening, world):
    async def scenario():
        listening._reaction_rng.value = 0.49
        await _talk(world, listening)
        await _frames(world, listening, 20, 0.4)
        listening._reaction_rng.value = 0.9
        await _frames(world, listening, 3000, 11.0)  # same turn, including early and length cuts
        await _frames(world, listening, 20, 0.4)
        assert _reactions(world) == [] and listening._reaction_rng.calls == 1
    asyncio.run(scenario())


def test_success_is_once_per_turn_too(listening, world):
    async def scenario():
        await _talk(world, listening)
        await _frames(world, listening, 20, 0.4)
        await _frames(world, listening, 3000, 11.0)  # resumes during playback; no fresh turn gap
        await _frames(world, listening, 20, 0.4)
        assert len(_reactions(world)) == 1
    asyncio.run(scenario())


@pytest.mark.parametrize("gap, expected", [(7.99, 1), (8.0, 2)])
def test_gap_and_no_repeat(listening, world, gap, expected):
    async def scenario():
        await _talk(world, listening)
        await _frames(world, listening, 20, 0.4)
        at = world.clock()
        world.clock.now = at + gap - 1.6
        await _frames(world, listening, 3000, 1.2)
        await _frames(world, listening, 20, 0.4)
        messages = _reactions(world)
        assert len(messages) == expected
        if expected == 2:
            assert [m["clip"]["id"] for m in messages] == ["react_mmhm", "react_oh"]
    asyncio.run(scenario())


def test_repeated_sad_turn_stays_silent_instead_of_substituting_a_cheerful_clip(listening, world):
    async def scenario():
        for _ in range(2):
            await _talk(world, listening, "我很難過")
            await _frames(world, listening, 20, 0.4)
            world.clock.now += 10
        assert [m["clip"]["id"] for m in _reactions(world)] == ["react_mm"]
    asyncio.run(scenario())


@pytest.mark.parametrize("seconds, expected", [(0.8, 0), (1.0, 1), (2.4, 1), (11.2, 1)])
def test_minimum_speech_and_only_quiet_end_not_early_or_length_cut(listening, world, seconds, expected):
    async def scenario():
        await _talk(world, listening, seconds=seconds)
        assert _reactions(world) == []
        await _frames(world, listening, 20, 0.4)
        assert len(_reactions(world)) == expected
    asyncio.run(scenario())


@pytest.mark.parametrize("lock, change", [("_handler_lock", "late"), ("_send_lock", "late"),
                                        ("_handler_lock", "speech"), ("_send_lock", "speech"),
                                        ("_send_lock", "risk"), ("_send_lock", "reply"),
                                        ("_send_lock", "no_target")])
def test_queued_reaction_is_rechecked_and_never_sent_late(listening, world, monkeypatch, lock, change):
    async def scenario():
        relay = listening
        await _talk(world, relay)
        async with getattr(relay, lock):
            await _frames(world, relay, 20, 0.4)
            assert not _reactions(world)
            if change == "late":
                world.clock.now += 0.11
            elif change == "speech":
                await _frames(world, relay, 3000, 0.02)
            elif change == "risk":
                relay._risk = object()
            elif change == "no_target":
                monkeypatch.setattr(ai_settings, "live_target", lambda: None)
            else:
                relay._reaction_answered = True
        await _settle()
        assert not _reactions(world)
    asyncio.run(scenario())


def test_stalled_microphone_does_not_make_an_old_utterance_a_new_reaction(listening, world):
    async def scenario():
        await _talk(world, listening)
        world.clock.now += 3
        await _frames(world, listening, 20, 0.4)
        assert not _reactions(world)
    asyncio.run(scenario())


def test_reaction_and_its_echo_leave_turns_and_quiet_timers_alone(listening, world):
    async def scenario():
        relay = listening
        ended = []
        relay._gate = SimpleNamespace(state=attention.ENGAGED, reply_ended=lambda *args: ended.append(args))
        await _talk(world, relay)
        fields = ("_patient", "_reachy", "_last_patient_at", "_speech_at", "_last_words_at", "_reply_due_at",
                  "_turns_added", "_warm", "_armed", "_pause_began")
        before = [getattr(relay, key) for key in fields]
        voiced = relay._utterances.last_voiced_at
        await _frames(world, relay, 20, 0.4)
        assert len(_reactions(world)) == 1
        await relay._on_robot_message({"type": "playing"})
        await _frames(world, relay, 3000, 0.4)  # the clip's echo
        await relay._on_robot_message({"type": "idle"})
        assert [getattr(relay, key) for key in fields] == before
        assert relay._utterances.last_voiced_at == voiced and ended == []
        assert world.db.rows() == []
    asyncio.run(scenario())


@pytest.mark.parametrize("version, expected", [("0.15.9", False), ("0.16.0", True), ("0.18.4", True)])
def test_real_start_gates_clip_support_and_reaction_adds_no_turn(companion, version, expected):
    async def scenario():
        relay, running = await _start(companion, version=version)
        relay.voice = None
        relay.face = lambda u_id, since=None: None
        relay._reaction_rng = Coin()
        await _speak(companion)
        assert relay._reaction_clips is expected and relay._phase == "running"
        before, count = companion.db.rows(), relay._turns_added
        await _talk(companion, relay)
        await _frames(companion, relay, 20, 0.4)
        assert bool(_reactions(companion)) is expected
        assert companion.db.rows() == before and relay._turns_added == count
        companion.robot.inbox.put_nowait({"type": "end", "reason": "stopped"})
        await _over(companion, running)
        assert companion.db.rows() == before
    asyncio.run(scenario())
