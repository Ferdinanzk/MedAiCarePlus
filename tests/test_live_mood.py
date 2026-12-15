"""The mood note (services/live_session.py MOOD_NOTES, with services/affect.py): before GPT-Live answers, the relay
tells it how the patient seems, from their words or, when the words say nothing, from the camera's reading of their
face, as an instruction appended to the running session. The harnesses are tests/test_live_relay_chat.py's (an older
robot's chat), tests/test_live_safety.py's (a screening hit) and tests/test_live_companion.py's (a stretch)."""

import asyncio
import logging
import time

import pytest

from app.services import affect, conversation, dose_emotion, live_session, monitor_service
from tests.test_live_companion import _speak, _start, companion  # noqa: F401 (companion is a fixture)
from tests.test_live_relay_chat import (FakeLive, _begin, _live, _over, _pcm, _reachy, _said, _settle, _sound,
                                        _step, world)  # noqa: F401 (world is a fixture)
from tests.test_live_safety import safe  # noqa: F401 (safe is a fixture)

SAD_WORDS = live_session.mood_note("zh-TW", "sad", "words")
LIFT = live_session.MOOD_NOTES["zh-TW"]["neutral"]


def _face(top, confidence):
    return lambda u_id, since=None: {"top": top, "confidence": confidence}


@pytest.fixture
def notes(monkeypatch):
    """Every instruction appended to a GPT-Live session, as (that session's audio chunks sent before it, text)."""
    appended = []

    async def instructions_append(self, text):
        appended.append((len(self.audio), text))

    monkeypatch.setattr(FakeLive, "instructions_append", instructions_append)
    return appended


def _texts(notes):
    return [text for _, text in notes]


async def _turn(w, relay, words, gap=3.0):
    """The patient says `words`, GPT-Live answers (its sound, then its words), and the turn closes `gap` s later."""
    await _live(w, _said(words))
    await _live(w, _sound(), _reachy("好的"))
    await _step(w, relay, gap)


async def _end(w, running):
    w.robot.inbox.put_nowait({"type": "end", "reason": "stopped"})
    await _over(w, running)


def test_the_notes_say_the_mood_and_how_it_was_read_and_never_to_say_it_aloud():
    assert live_session.mood_note("zh-TW", "sad", "face", 0.72) == live_session.MOOD_NOTES["zh-TW"]["sad"].format(
        basis="從臉部表情判斷（把握約 72%）")
    assert "judging by their words, they seem happy" in live_session.mood_note("en", "happy", "words")
    assert live_session.mood_note("en", None, "lift") == live_session.MOOD_NOTES["en"]["neutral"]
    for language in ("zh-TW", "en"):
        for kind in ("sad", "worried", "happy"):
            note = live_session.MOOD_NOTES[language][kind]
            assert ("不要說出來" in note) if language == "zh-TW" else ("never say it aloud" in note)


def test_sad_words_wait_for_reply_end_and_everyday_talk_later_lifts_the_note(world, notes, caplog):
    async def scenario():
        caplog.set_level(logging.INFO, logger=live_session.__name__)
        relay, running = await _begin(world)
        relay.face = lambda u_id, since=None: None                # no camera reading
        await _live(world, _said("我今天很難過"))
        assert notes == [] and relay._segment is None and relay._armed
        assert relay._mood_held["source"] == "words"
        await _live(world, _sound(), _reachy("我在這陪您"))
        assert notes == []
        await _step(world, relay, 3.0)
        assert _texts(notes) == [SAD_WORDS] and relay._mood_held is None
        mood_logs = [r.getMessage() for r in caplog.records if "mood note" in r.getMessage()]
        assert any("deferred" in line for line in mood_logs)
        assert any("released at reply sound end" in line for line in mood_logs)
        assert all("我今天很難過" not in line for line in mood_logs)
        await _turn(world, relay, "我真的好難過")
        assert _texts(notes) == [SAD_WORDS]                       # only a change is told
        await _turn(world, relay, "對了，今天天氣怎麼樣")
        assert _texts(notes) == [SAD_WORDS]                       # 3 s later: the mood stands
        await _step(world, relay, live_session.AFFECT_HOLD_SECONDS)
        await _turn(world, relay, "那明天呢")
        assert _texts(notes) == [SAD_WORDS, LIFT] and relay._mood_sent is None
        await _end(world, running)

    asyncio.run(scenario())


def test_a_clear_face_waits_for_the_answer_to_words_that_say_nothing(world, notes):
    async def scenario():
        relay, running = await _begin(world)
        relay.face = _face("sad", 0.72)
        await _live(world, _said("今天天氣怎麼樣"))
        assert notes == [] and relay._armed and relay._mood_held["source"] == "face"
        await _live(world, _sound(), _reachy("今天晴天"))
        await _step(world, relay, 3.0)
        assert _texts(notes) == [live_session.mood_note("zh-TW", "sad", "face", 0.72)]
        assert "把握約 72%" in notes[0][1]
        await _turn(world, relay, "那明天呢")
        await _step(world, relay, live_session.AFFECT_HOLD_SECONDS)
        await _turn(world, relay, "後天呢")                         # the face still shows it: never lifted
        assert len(notes) == 1
        await _end(world, running)

    asyncio.run(scenario())


@pytest.mark.parametrize("top, confidence", [("sad", 0.49), ("neutral", 0.9), ("angry", 0.8), ("surprise", 0.8)])
def test_an_unclear_or_other_face_tells_nothing(world, notes, top, confidence):
    async def scenario():
        relay, running = await _begin(world)
        relay.face = _face(top, confidence)
        await _turn(world, relay, "今天天氣怎麼樣")
        assert notes == []
        await _end(world, running)

    asyncio.run(scenario())


def test_the_words_outrank_the_face(world, notes):
    async def scenario():
        relay, running = await _begin(world)
        relay.face = _face("happy", 0.9)
        await _live(world, _said("我今天很難過"))
        assert notes == [] and relay._mood_held["kind"] == "sad"  # a smile cannot replace the held words
        await _live(world, _sound(), _reachy("我在這陪您"))
        await _step(world, relay, 3.0)
        await _turn(world, relay, "今天天氣怎麼樣")
        assert _texts(notes) == [SAD_WORDS]                       # nor a little later
        await _step(world, relay, live_session.AFFECT_HOLD_SECONDS)
        await _turn(world, relay, "那明天呢")
        assert _texts(notes) == [SAD_WORDS, live_session.mood_note("zh-TW", "happy", "face", 0.9)]
        await _end(world, running)

    asyncio.run(scenario())


def test_a_note_while_gpt_live_speaks_is_held_until_its_sound_ends(world, notes):
    """A note that reached GPT-Live mid-answer cut that answer off (A/B test of 8 Nov 2026: a late "happy" from the
    words cut 4 of 4 answers). So while GPT-Live's sound plays the note waits, and goes once that sound has ended."""
    async def scenario():
        relay, running = await _begin(world)
        relay.face = lambda u_id: None
        await _live(world, _said("今天天氣怎麼樣"), _sound(), _reachy("今天晴天"))
        assert relay._segment is not None and notes == []        # GPT-Live is answering
        await _live(world, _said("可是我好難過"))                   # its transcript of the patient lags its answer
        assert notes == [] and relay._mood_held["kind"] == "sad"  # held, not sent mid-answer
        await _live(world, _sound())
        assert notes == []
        await _step(world, relay, max(live_session.HOLD_SECONDS, live_session.TAIL_SECONDS) + 0.1)   # its sound ends
        assert relay._segment is None and _texts(notes) == [SAD_WORDS] and relay._mood_held is None
        assert relay._mood_sent == "sad"
        await _end(world, running)

    asyncio.run(scenario())


def test_only_the_latest_held_note_goes_and_a_lower_reading_never_replaces_the_words(world, notes):
    async def scenario():
        relay, running = await _begin(world)
        relay.face = lambda u_id: None
        await _live(world, _said("今天天氣怎麼樣"), _sound())
        await _live(world, _said("我好難過"))
        assert relay._mood_held["kind"] == "sad"
        relay.face = _face("happy", 0.9)
        await relay._mood_from_face(world.clock.now)              # a smile while GPT-Live answers: the words outrank it
        assert relay._mood_held["kind"] == "sad"
        await relay._tell_mood("worried", world.clock.now, "words")   # newer words: they replace the held note
        assert relay._mood_held["kind"] == "worried" and notes == []
        await _step(world, relay, max(live_session.HOLD_SECONDS, live_session.QUIET_SECONDS) + 0.1)
        assert _texts(notes) == [live_session.mood_note("zh-TW", "worried", "words")]
        await _end(world, running)

    asyncio.run(scenario())


def test_no_note_while_a_screening_hit_holds(safe, notes):
    async def scenario():
        relay, running = await _begin(safe)
        relay.face = _face("sad", 0.9)
        assert conversation.screen("我真的不想活了")
        await _live(safe, _said("我真的不想活了"))                  # the screen holds before the face is read
        await _step(safe, relay, 0.45)                            # confirmed: the chat is blocked
        await _over(safe, running)
        assert notes == []

    asyncio.run(scenario())


def test_no_answer_keeps_the_words_note_until_an_accepted_onset(world, notes, monkeypatch, caplog):
    async def scenario():
        caplog.set_level(logging.INFO, logger=live_session.__name__)
        relay, running = await _begin(world)
        relay.face = lambda u_id, since=None: None
        await _live(world, _said("我今天很難過"))
        await _step(world, relay, live_session.TURN_GAP_SECONDS + 0.1)
        await relay._release_mood(world.clock.now)
        assert notes == [] and relay._mood_held is not None and relay._armed
        monkeypatch.setattr(live_session.config, "LIVE_ENERGY_GATE", "on")
        monkeypatch.setattr(relay, "_onset_energy", lambda now: {"loud": False, "floor": None})
        await relay._on_speech()
        assert notes == [] and relay._mood_held is not None
        monkeypatch.setattr(relay, "_onset_energy", lambda now: {"loud": True, "floor": None})
        await relay._on_speech()
        assert _texts(notes) == [SAD_WORDS] and relay._mood_held is None and relay._armed
        assert any("released at patient onset" in r.getMessage() for r in caplog.records)
        await _end(world, running)

    asyncio.run(scenario())


@pytest.mark.parametrize("source, kind", [("face", "happy"), ("lift", None)])
def test_face_and_lift_wait_while_an_answer_is_owed(world, notes, source, kind):
    async def scenario():
        relay, running = await _begin(world)
        relay.face = lambda u_id, since=None: None
        relay._mood_sent, relay._mood_source = "sad", "words"
        relay._mood_at = world.clock.now - live_session.AFFECT_HOLD_SECONDS
        await _live(world, _said("今天天氣怎麼樣"))
        await relay._tell_mood(kind, world.clock.now, source)
        assert relay._armed and relay._segment is None and notes == []
        assert relay._mood_held["source"] == source
        await relay._release_mood(world.clock.now)
        assert notes == [] and relay._mood_held is not None
        await relay._on_speech()
        assert _texts(notes) == [live_session.mood_note("zh-TW", kind, source)]
        await _end(world, running)

    asyncio.run(scenario())


@pytest.mark.parametrize("blocked", ["risk", "screening", "pausing", "paused"])
def test_a_held_note_is_discarded_on_a_blocked_release(world, notes, blocked):
    async def scenario():
        relay, running = await _begin(world)
        await relay._tell_mood("sad", world.clock.now, "words")
        assert relay._mood_held is not None and notes == []
        if blocked == "risk":
            relay._risk = "self_harm"
        elif blocked == "screening":
            relay._hit_at = world.clock.now
        else:
            relay._phase = blocked
        await relay._release_mood(world.clock.now, at_onset=True)
        assert notes == [] and relay._mood_held is None
        if blocked in {"risk", "screening"}:
            await relay._tell_mood("happy", world.clock.now, "face", at_onset=True)
            assert notes == [] and relay._mood_held is None
        relay._risk = relay._hit_at = None
        relay._phase = "running"
        await _end(world, running)

    asyncio.run(scenario())


def test_a_stretch_is_told_the_face_before_it_hears_the_words_that_started_it(companion, notes):
    async def scenario():
        relay, running = await _start(companion)
        relay._mood_held = {"kind": "worried", "source": "words", "at": companion.clock.now, "confidence": None}
        relay.face = _face("sad", 0.8)
        kept = [_pcm(level, 100) for level in range(1, 11)]
        for frame in kept:
            companion.robot.inbox.put_nowait(frame)
        await _settle()
        await _speak(companion)                                   # the patient begins: a stretch starts
        (client,) = companion.clients
        assert client.audio == kept
        assert relay._armed and relay._mood_held is None   # the previous stretch's note was cleared
        assert notes == [(0, live_session.mood_note("zh-TW", "sad", "face", 0.8))]   # before any of their audio
        relay.face = _face("happy", 0.8)
        await _speak(companion)                                   # they begin again, mid-stretch, smiling now
        assert _texts(notes)[-1] == live_session.mood_note("zh-TW", "happy", "face", 0.8)
        await _end(companion, running)

    asyncio.run(scenario())


def test_patient_face_since_reads_the_turns_own_span(monkeypatch):
    """16 Nov 2026: a turn's emotion read the last 4 s at its close, so a face scored early in a longer turn, then lost
    to identity flicker, was never counted (20 of 47 turns that day had no face)."""
    registry = monitor_service.MonitorRegistry()
    monkeypatch.setattr(monitor_service, "registry", registry)
    session = registry.start(7, None, "Pearl", "Pearl", mode="observe", client_type="reachy", checkin_search=True)
    now = time.monotonic()
    dose_emotion.add_sample(session, now - 9.0, {"happy": 1.0}, False, "server")      # before the turn
    dose_emotion.add_sample(session, now - 6.0, {"sad": 0.9, "neutral": 0.1}, False, "server")   # early in it
    assert live_session.patient_face(7) is None                   # nothing in the last 4 s
    face = live_session.patient_face(7, since=now - 7.0)
    assert (face["top"], face["confidence"], face["n"]) == ("sad", 0.9, 1)
    assert live_session.patient_face(7, since=now - 10.0)["n"] == 2


def test_face_missing_says_why_a_turn_has_no_face(monkeypatch):
    registry = monitor_service.MonitorRegistry()
    monkeypatch.setattr(monitor_service, "registry", registry)
    assert live_session.face_missing(7) == "no_session"
    session = registry.start(7, None, "Pearl", "Pearl", mode="observe", client_type="reachy", checkin_search=True)
    assert live_session.face_missing(7) == "not_verified"         # faces are scored only for the verified patient
    now = time.monotonic()
    session.identity_hits, session.verified_at, session.confirmed_at = 2, now, now
    assert live_session.face_missing(7) == "no_samples"
    dose_emotion.add_sample(session, now, {"sad": 1.0}, True, "server")
    assert live_session.face_missing(7) == "occluded"             # only with the mouth covered
    session.ended = True
    assert live_session.face_missing(7) == "no_session"


def test_a_turns_emotion_reads_the_face_from_just_before_its_first_words(world, notes):
    async def scenario():
        relay, running = await _begin(world)
        asked = []

        def face(u_id, since=None):
            asked.append(since)
            return {"top": "sad", "confidence": 0.46, "n": 20, "window_s": 9.0,
                    "probs": {"sad": 0.46, "neutral": 0.47, "happy": 0.04, "fear": 0.03}}

        relay.face = face
        first = world.clock.now
        await _live(world, _said("今天天氣"))
        await _step(world, relay, 1.0)
        await _live(world, _said("怎麼樣"))
        await _step(world, relay, 3.0)
        assert asked[-1] == pytest.approx(first - live_session.FACE_LEAD_SECONDS)   # the turn's own span
        emotion = [turn for turn in world.db.turns if turn["role"] == "patient"][-1]["metrics"]["emotion"]
        assert emotion["face"] == {"top": "sad", "confidence": 0.46, "n": 20, "window_s": 9.0,
                                   "probs": {"sad": 0.46, "neutral": 0.47, "happy": 0.04, "fear": 0.03}}
        assert emotion["label"] == "neutral" and emotion["weights"] == {"face": 1.0} and emotion["v"] == 2
        assert emotion["missing"]["face"] is None and emotion["probs"]["sad"] == pytest.approx(0.46)
        await _end(world, running)

    asyncio.run(scenario())


def test_patient_face_averages_the_robot_sessions_recent_uncovered_faces(monkeypatch):
    registry = monitor_service.MonitorRegistry()
    monkeypatch.setattr(monitor_service, "registry", registry)
    assert live_session.patient_face(7) is None                   # no session
    session = registry.start(7, None, "Pearl", "Pearl", mode="observe", client_type="reachy", checkin_search=True)
    assert live_session.patient_face(7) is None                   # no face scored
    now = time.monotonic()
    dose_emotion.add_sample(session, now - live_session.MOOD_FACE_SECONDS - 1, {"happy": 1.0}, False, "server")
    dose_emotion.add_sample(session, now - 1, {"sad": 0.8, "neutral": 0.2}, False, "server")
    dose_emotion.add_sample(session, now - 0.5, {"sad": 0.6, "neutral": 0.4}, False, "server")
    dose_emotion.add_sample(session, now, {"happy": 1.0}, True, "server")   # mouth covered: left out
    face = live_session.patient_face(7)
    assert (face["top"], face["confidence"], face["n"]) == ("sad", 0.7, 2)
    assert face["probs"]["sad"] == pytest.approx(0.7) and face["window_s"] == pytest.approx(4.0, abs=0.1)
    assert affect.face_kind(live_session.patient_face(7)) == "sad"
    assert live_session.patient_face(8) is None                   # another patient
    session.client_type = "browser"
    assert live_session.patient_face(7) is None                   # only the robot's camera counts
    session.client_type, session.ended = "reachy", True
    assert live_session.patient_face(7) is None                   # an ended session
