"""The patient's voice in the mood (8 Nov 2026): services/voice_emotion.py cuts the robot's microphone stream into
utterances and reads each with a speech-emotion model; affect.fuse joins that reading with the words and the face;
the live relay tells GPT-Live a clear mood from the voice before it answers and stores an emotion with every patient
turn. The model itself is replaced by a fake reader here (the real one is not in the repository)."""

import asyncio
import math

import numpy as np
import pytest

from app import config
from app.services import affect, live_session, voice_emotion
from tests.test_live_companion import _speak, _start, companion  # noqa: F401 (companion is a fixture)
from tests.test_live_mood import _end, _texts, notes  # noqa: F401 (notes is a fixture)
from tests.test_live_relay_chat import _begin, _live, _pcm, _said, _settle, _sound, _step, world  # noqa: F401
from tests.test_live_safety import safe  # noqa: F401 (safe is a fixture)

QUIET, LOUD = 20, 3000


def _frames(level, seconds, ms=100):
    return [_pcm(level, ms) for _ in range(round(seconds * 1000 / ms))]


def _feed(utterances, frames, echo=False):
    out = []
    for frame in frames:
        out += utterances.feed(frame, 0.0, echo=echo)
    return out


def _reading(kind="sad", p=0.7, seconds=1.5, rest="neutral"):
    """A reading with `p` on `kind` and the rest on `rest` (a list spreads it evenly)."""
    probs = {k: 0.0 for k in voice_emotion.KINDS}
    probs[kind] = p
    rest = [rest] if isinstance(rest, str) else rest
    for k in rest:
        probs[k] = round((1.0 - p) / len(rest), 3)
    top = max(probs, key=probs.get)
    return {"probs": probs, "top": top, "confidence": probs[top], "seconds": seconds, "ms": 5}


# ── the voice detector ──────────────────────────────────────────────────────────────────────────────────────────

def test_one_utterance_between_two_quiet_stretches():
    utterances = voice_emotion.Utterances()
    found = _feed(utterances, _frames(QUIET, 1.0) + _frames(LOUD, 1.5) + _frames(QUIET, 1.0))
    assert len(found) == 1 and not found[0].early
    assert found[0].voiced_seconds == pytest.approx(1.5)
    assert found[0].seconds == pytest.approx(1.5)            # the quiet after it is trimmed
    assert len(found[0].pcm) == 2 * 16000 * 1.5


def test_a_short_sound_gets_no_reading():
    utterances = voice_emotion.Utterances()
    assert _feed(utterances, _frames(QUIET, 1.0) + _frames(LOUD, 0.4) + _frames(QUIET, 1.0)) == []


def test_a_short_pause_inside_a_sentence_does_not_cut_it():
    utterances = voice_emotion.Utterances()
    found = _feed(utterances, _frames(QUIET, 1.0) + _frames(LOUD, 0.8) + _frames(QUIET, 0.3) + _frames(LOUD, 0.8)
                  + _frames(QUIET, 1.0))
    assert len(found) == 1 and found[0].voiced_seconds == pytest.approx(1.6)


def test_reachys_sound_is_never_read_and_ends_an_open_utterance():
    utterances = voice_emotion.Utterances()
    assert _feed(utterances, _frames(LOUD, 3.0), echo=True) == []        # its own voice in the microphone
    found = _feed(utterances, _frames(QUIET, 1.0) + _frames(LOUD, 1.0))
    assert found == []                                                   # still speaking
    found = _feed(utterances, _frames(LOUD, 0.1), echo=True)             # Reachy talks over them
    assert len(found) == 1 and found[0].voiced_seconds == pytest.approx(1.0)


def test_a_long_utterance_is_read_early_once_then_in_full():
    utterances = voice_emotion.Utterances()
    found = _feed(utterances, _frames(QUIET, 1.0) + _frames(LOUD, 3.0) + _frames(QUIET, 1.0))
    assert [u.early for u in found] == [True, False]
    assert found[0].voiced_seconds == pytest.approx(voice_emotion.EARLY_SECONDS)
    assert found[1].voiced_seconds == pytest.approx(3.0)


def test_speech_without_a_pause_is_cut_at_the_longest_utterance():
    utterances = voice_emotion.Utterances()
    found = [u for u in _feed(utterances, _frames(QUIET, 1.0) + _frames(LOUD, 12.0) + _frames(QUIET, 1.0))
             if not u.early]
    assert [round(u.seconds, 1) for u in found] == [voice_emotion.MAX_SECONDS, 2.0]


def test_the_noise_floor_follows_a_noisy_room():
    utterances = voice_emotion.Utterances()
    # A steady 400 hum (over MIN_SPEECH_RMS) is the room once the floor knows it; speech three times louder is not
    found = _feed(utterances, _frames(400, 6.0) + _frames(1500, 1.5) + _frames(400, 1.0))
    assert [round(u.voiced_seconds, 1) for u in found if not u.early][-1] == 1.5


def test_each_utterance_carries_its_signal_to_noise_ratio():
    """16 Nov 2026: faint microphone noise made the model read plain voices as sad (AB_REPORT), so each utterance says
    how far its voice stood above the room's noise floor."""
    utterances = voice_emotion.Utterances()
    (noisy,) = _feed(utterances, _frames(60, 2.0) + _frames(400, 1.5) + _frames(60, 1.0))
    assert noisy.snr_db == pytest.approx(20 * math.log10(400 / 60), abs=1.5)   # about 16.5 dB
    (clean,) = _feed(voice_emotion.Utterances(), _frames(QUIET, 1.0) + _frames(LOUD, 1.5) + _frames(QUIET, 1.0))
    assert clean.snr_db > 30                       # the floor creeps up a little under 1.5 s of loud speech
    early, full = _feed(voice_emotion.Utterances(), _frames(QUIET, 1.0) + _frames(LOUD, 3.0) + _frames(QUIET, 1.0))
    assert early.early and early.snr_db > 20 and full.snr_db > 20


def test_the_floor_and_the_last_loud_window_for_the_energy_check():
    utterances = voice_emotion.Utterances()
    assert utterances.floor is None and utterances.last_voiced_at is None
    for step, frame in enumerate(_frames(400, 20.0)):                    # a TV's steady level
        utterances.feed(frame, step * 0.1)
    assert utterances.floor == pytest.approx(400, abs=1)                 # it became the floor at once
    assert utterances.last_voiced_at == 0.0                              # only its very first window counted
    utterances.feed(_pcm(400, 100), 30.0)
    assert utterances.last_voiced_at == 0.0                              # the same level is no speech now
    utterances.feed(_pcm(1500, 100), 31.0)
    assert utterances.last_voiced_at == 31.0                             # a voice three times the floor is
    utterances.feed(_pcm(LOUD, 100), 32.0, echo=True)
    assert utterances.last_voiced_at == 31.0                             # Reachy's own sound never counts


def test_frames_of_any_size_are_cut_into_windows():
    utterances = voice_emotion.Utterances()
    frames = [_pcm(QUIET, 30)] * 33 + [_pcm(LOUD, 30)] * 50 + [_pcm(QUIET, 30)] * 33
    found = _feed(utterances, frames)
    assert len(found) == 1 and found[0].voiced_seconds == pytest.approx(1.5, abs=0.03)


# ── readings, thresholds, fusion ────────────────────────────────────────────────────────────────────────────────

def test_kind_needs_the_threshold_of_its_feeling():
    assert voice_emotion.kind(_reading("sad", voice_emotion.VOICE_MIN["sad"])) == "sad"
    assert voice_emotion.kind(_reading("sad", voice_emotion.VOICE_MIN["sad"] - 0.01)) is None
    assert voice_emotion.kind(_reading("worried", 0.9)) is None           # the voice only ever says sad (CASIA)
    assert voice_emotion.kind(_reading("happy", 0.95)) is None
    assert voice_emotion.kind(_reading("angry", 0.9)) is None             # anger gives no affect, as for the face
    assert voice_emotion.kind(None) is None and voice_emotion.kind({"top": "sad"}) is None


def test_combine_weights_a_turns_utterances_by_length():
    turn = voice_emotion.combine([_reading("sad", 0.9, seconds=3.0), _reading("happy", 0.9, seconds=1.0)])
    assert turn["top"] == "sad" and turn["utterances"] == 2
    assert turn["probs"]["sad"] == pytest.approx(0.675) and turn["probs"]["happy"] == pytest.approx(0.225)
    assert voice_emotion.combine([]) is None


def test_combine_weights_the_signal_to_noise_ratio_by_length_too():
    turn = voice_emotion.combine([{**_reading("sad", 0.9, seconds=3.0), "snr_db": 30.0},
                                  {**_reading("sad", 0.9, seconds=1.0), "snr_db": 10.0}])
    assert turn["snr_db"] == pytest.approx(25.0)
    assert voice_emotion.combine([_reading("sad", 0.9)])["snr_db"] is None   # no utterance said it


class _Session:
    """The ECAPA model's interface: log-mel [1, 80, frames] in; emotion logits [1, 7] (LABELS order) and
    valence-arousal-dominance [1, 3] out."""

    def __init__(self, logits=(0.0, 0.0, 3.0, 0.0, 0.0, 2.0, 0.0)):
        self.logits, self.frames = logits, []

    def run(self, outputs, feeds):
        assert list(feeds) == ["log_mel"] and feeds["log_mel"].dtype == np.float32
        assert feeds["log_mel"].shape[:2] == (1, 80)
        self.frames.append(feeds["log_mel"].shape[2])
        return [np.array([self.logits], dtype=np.float32), np.array([[0.5, 0.5, 0.5]], dtype=np.float32)]


def _fake_model(session):
    model = voice_emotion.VoiceEmotionModel(path="missing.onnx")
    model.session = session
    return model


def test_the_model_folds_its_labels_onto_the_kinds():
    session = _Session()
    reading = _fake_model(session).read(np.full(16000, 500, dtype="<i2").tobytes())
    assert session.frames == [101]                                       # 1 s: one piece, a frame every 10 ms
    assert reading["top"] == "sad" and reading["seconds"] == 1.0
    assert reading["probs"]["worried"] == pytest.approx(reading["probs"]["sad"] / math.e, abs=0.002)   # fear
    assert reading["probs"]["other"] == pytest.approx(reading["probs"]["angry"] * 2, abs=0.002)   # surprise+disgust
    assert sum(reading["probs"].values()) == pytest.approx(1.0, abs=0.01)
    assert _fake_model(session).read(b"\x00\x00" * 100) is None          # too short to read


def test_a_long_utterance_is_read_in_windows_as_the_robot_reads_it():
    session = _Session()
    model = _fake_model(session)
    model.read(np.full(4 * 16000, 500, dtype="<i2").tobytes())           # up to 4 s: one piece
    assert session.frames == [401]
    session.frames.clear()
    model.read(np.full(6 * 16000, 500, dtype="<i2").tobytes())           # 3 s windows every 1.5 s
    assert session.frames == [301, 301, 301]
    session.frames.clear()
    reading = model.read(np.full(10 * 16000, 500, dtype="<i2").tobytes())   # only its last 8 s; the last window
    assert session.frames == [301] * 5 and reading["seconds"] == 8.0         # ends where the utterance ends


def _voice_like(seconds):
    """A voice-like sound: harmonics of a wavering pitch, its loudness rising and falling, a little noise."""
    t = np.arange(int(seconds * 16000)) / 16000
    phase = 2 * np.pi * np.cumsum(180 + 40 * np.sin(2 * np.pi * 3 * t)) / 16000
    x = sum(np.sin(k * phase) / k for k in range(1, 6)) * (0.5 + 0.5 * np.sin(2 * np.pi * 0.7 * t) ** 2)
    x = 0.2 * x + 0.01 * np.random.default_rng(0).standard_normal(len(t))
    return (np.clip(x, -1, 1) * 32767).astype("<i2").tobytes()


@pytest.mark.skipif(not config.VOICE_EMOTION_MODEL_PATH.is_file(), reason="the model file is not in the repository")
@pytest.mark.parametrize("seconds, expected", [
    # The robot app's own SpeechBranch (multimodal/speech.py) on the same sound, folded onto KINDS (10 Dec 2026)
    (2.5, {"neutral": 0.2117, "happy": 0.2047, "sad": 0.0595, "angry": 0.1329, "other": 0.3313, "worried": 0.0599}),
    (6.0, {"neutral": 0.1849, "happy": 0.2087, "sad": 0.0614, "angry": 0.1308, "other": 0.3618, "worried": 0.0524}),
])
def test_the_real_model_reads_as_the_robot_app_does(seconds, expected):
    model = voice_emotion.VoiceEmotionModel()
    assert model.available, model.error                                  # the file passed its SHA-256 check
    reading = model.read(_voice_like(seconds))
    assert reading["probs"] == pytest.approx(expected, abs=0.002)


def test_without_the_model_file_the_voice_is_off(tmp_path):
    model = voice_emotion.VoiceEmotionModel(tmp_path / "missing.onnx")
    assert not model.available and "no voice emotion model" in model.error
    assert model.read(b"\x00\x00" * 32000) is None


def test_fuse_the_words_decide_when_they_carry_a_feeling():
    assert affect.fuse("happy", _reading("sad", 0.9), {"top": "sad", "confidence": 0.9}) == {
        "label": "happy", "confidence": None, "source": "words", "weights": {"words": 1.0}, "probs": None}
    assert affect.fuse("sad", None, {"top": "happy", "confidence": 0.83, "n": 20})["label"] == "sad"   # 11:35:25


# The weighted pooling (16 Nov 2026): the face weighted by its samples, the voice by its signal-to-noise ratio, the
# voice telling only sadness; the pooled top mood counts at affect.FUSED_MIN (0.5)
@pytest.mark.parametrize("voice, face, expected", [
    (_reading("sad", 0.7), None, ("neutral", None, None)),                   # the voice alone never decides
    (_reading("sad", 0.45), None, ("neutral", None, None)),                  # the voice alone needs FUSED_MIN now
    (None, {"top": "fear", "confidence": 0.6}, ("worried", 0.6, "face")),
    (_reading("sad", 0.7), {"top": "sad", "confidence": 0.8}, ("sad", 0.766, "voice+face")),
    (_reading("happy", 0.8), {"top": "sad", "confidence": 0.6}, ("sad", 0.6, "face")),   # no sadder than chance: out
    (_reading("sad", 0.6), {"top": "happy", "confidence": 0.9}, ("happy", 0.676, "voice+face")),   # the face weighs
    (_reading("sad", 0.3), {"top": "sad", "confidence": 0.45}, ("neutral", None, None)),   # more; neither is clear
    (_reading("sad", 0.3), {"top": "neutral", "confidence": 0.9}, ("neutral", None, None)),
    (None, None, ("neutral", None, None)),
])
def test_fuse_the_voice_and_the_face(voice, face, expected):
    fused = affect.fuse(None, voice, face)
    assert (fused["label"], fused["confidence"], fused["source"]) == expected


WEAK_SAD_FACE = {"top": "sad", "confidence": 0.46, "n": 20,   # 00:37:58 and 00:38:28 on 16 Nov: thrown away at 0.5
                 "probs": {"sad": 0.46, "neutral": 0.40, "happy": 0.04, "fear": 0.03, "angry": 0.03, "surprise": 0.02,
                           "disgust": 0.02}}


def test_a_weak_sad_face_and_a_sad_voice_that_agree_are_sad_together():
    assert affect.fuse(None, None, WEAK_SAD_FACE)["label"] == "neutral"           # the face alone is not clear
    together = affect.fuse(None, {**_reading("sad", 0.6), "snr_db": 25.0}, WEAK_SAD_FACE)
    assert (together["label"], together["source"]) == ("sad", "voice+face")
    assert together["confidence"] == pytest.approx(0.554, abs=0.002)
    assert together["weights"] == {"face": 0.625, "voice": 0.375}               # 0.5 : 0.3, renormalised
    assert sum(together["probs"].values()) == pytest.approx(1.0, abs=0.01)


def test_a_voice_at_low_signal_to_noise_is_ignored():
    """AB_REPORT of 8 Nov: with microphone noise at RMS 60 the model read plain voices as sad at 0.78-0.98."""
    faint = {**_reading("sad", 0.95), "snr_db": 8.0}
    assert affect.voice_weight(faint) == 0.0
    assert affect.fuse(None, faint, None) == {"label": "neutral", "confidence": None, "source": None, "weights": {},
                                              "probs": None}
    assert affect.fuse(None, faint, WEAK_SAD_FACE)["weights"] == {"face": 1.0}
    clear = {**_reading("sad", 0.95), "snr_db": 25.0}
    assert affect.fuse(None, clear, None)["label"] == "neutral"                    # never the voice alone (16 Nov)
    assert affect.fuse(None, clear, None, voice_alone=True)["label"] == "sad"      # the opt-in voice notes only
    assert affect.voice_weight({**_reading("sad", 0.95), "snr_db": 15.0}) == pytest.approx(0.15)


def test_the_face_weighs_by_how_many_faces_it_averages():
    assert affect.face_weight({"top": "sad", "confidence": 0.7, "n": 20}) == pytest.approx(affect.FACE_WEIGHT)
    assert affect.face_weight({"top": "sad", "confidence": 0.7, "n": 3}) == pytest.approx(0.15)
    assert affect.face_weight({"top": "sad", "confidence": 0.7}) == pytest.approx(affect.FACE_WEIGHT)   # not said
    glance = affect.fuse(None, {**_reading("sad", 0.8), "snr_db": 15.0}, {"top": "happy", "confidence": 0.7, "n": 3})
    assert glance["weights"] == {"face": 0.5, "voice": 0.5} and glance["label"] == "neutral"


PLAIN_FACE = {"neutral": 0.85, "happy": 0.05, "sad": 0.04, "fear": 0.02, "angry": 0.02, "surprise": 0.01,
              "disgust": 0.01}
HAPPY_FACE = {"happy": 0.75, "neutral": 0.15, "sad": 0.04, "fear": 0.02, "angry": 0.02, "surprise": 0.01,
              "disgust": 0.01}


@pytest.mark.parametrize("probs", [PLAIN_FACE, HAPPY_FACE])
@pytest.mark.parametrize("n", [1, 3, 5])
def test_the_voice_never_contradicts_a_face_of_few_samples(probs, n):
    """Review of 16 Nov 2026: a face averaging few samples weighs little, so a voice read sad at 0.93 at 25 dB (how
    the model read plain and happy voices with faint noise) outvoted a plain or happy face (sad 0.53-0.87). A pooled
    mood the face itself gives no more than chance leaves the turn neutral; the pool is still said."""
    loud_sad = {**_reading("sad", 0.93), "snr_db": 25.0}
    face = {"top": max(probs, key=probs.get), "confidence": max(probs.values()), "n": n, "probs": probs}
    fused = affect.fuse(None, loud_sad, face)
    assert (fused["label"], fused["confidence"], fused["source"]) == ("neutral", None, None)
    assert set(fused["weights"]) == {"face", "voice"} and fused["probs"]["sad"] > affect.FUSED_MIN
    assert affect.fuse(None, loud_sad, face, voice_alone=True)["label"] == "sad"   # the opt-in voice notes only


def test_fuse_with_the_face_alone_is_the_face_rule():
    for top, confidence in (("sad", 0.72), ("sad", 0.49), ("happy", 0.9), ("angry", 0.9), ("neutral", 0.9)):
        face = {"top": top, "confidence": confidence}
        kind = affect.face_kind(face)
        assert affect.fuse(None, None, face)["label"] == (kind or "neutral")


def test_the_voice_notes_say_how_it_was_read():
    assert "從他說話的聲音判斷（把握約 70%）" in live_session.mood_note("zh-TW", "sad", "voice", 0.7)
    assert "judging by their voice and face (about 80% sure)" in live_session.mood_note("en", "sad", "voice+face", 0.8)
    sad = live_session.MOOD_NOTES["zh-TW"]["sad"]
    assert "安慰" in sad and "陪著他" in sad and "不要說出來" in sad
    assert "comforting" in live_session.MOOD_NOTES["en"]["sad"]


# ── the relay ───────────────────────────────────────────────────────────────────────────────────────────────────

def _voice_reader(kind="sad", p=0.7, calls=None):
    async def read(pcm):
        if calls is not None:
            calls.append(len(pcm))
        return _reading(kind, p, seconds=len(pcm) / 32000)
    return read


async def _drain(w):
    while not w.robot.inbox.empty():
        await _settle()
    await _settle()


async def _speak_into_microphone(w, seconds, level=LOUD):
    for frame in _frames(QUIET, 1.0) + _frames(level, seconds) + _frames(QUIET, 0.6):
        w.robot.inbox.put_nowait(frame)
    await _drain(w)


@pytest.fixture
def voice_notes(monkeypatch):
    """config.LIVE_VOICE_MOOD_NOTES on: a voice reading may tell GPT-Live a mood note on its own."""
    monkeypatch.setattr(config, "LIVE_VOICE_MOOD_NOTES", True)


def test_a_sad_voice_is_told_before_any_words_and_stored_with_the_turn(world, notes, voice_notes):
    async def scenario():
        relay, running = await _begin(world)
        relay.face, relay.voice = (lambda u_id, since=None: None), _voice_reader("sad", 0.7)
        await _speak_into_microphone(world, 1.5)
        assert _texts(notes) == [live_session.mood_note("zh-TW", "sad", "voice", 0.7)]
        await _live(world, _said("今天天氣怎麼樣"))                 # words without a feeling
        await _live(world, _sound())
        await _step(world, relay, 3.0)
        patient = [turn for turn in world.db.turns if turn["role"] == "patient"][-1]
        emotion = patient["metrics"]["emotion"]
        assert (emotion["label"], emotion["source"], emotion["words"]) == ("neutral", None, None)   # voice alone
        assert emotion["voice"]["top"] == "sad" and emotion["voice"]["utterances"] == 1
        assert len(notes) == 1                                       # only a change is told
        await _end(world, running)

    asyncio.run(scenario())


def test_gpt_lives_silent_stream_does_not_hide_the_patients_voice(world, notes, voice_notes):
    """GPT-Live streams audio frames all the time, all-zero or near-silent between its replies (seen with the real
    GPT-Live on 8 Nov 2026): only its sound is echo, so a patient speaking meanwhile is still read."""
    async def scenario():
        relay, running = await _begin(world)
        calls = []
        relay.face, relay.voice = (lambda u_id, since=None: None), _voice_reader("sad", 0.7, calls)
        await _live(world, _sound(0), _sound(QUIET))
        await _speak_into_microphone(world, 1.5)
        assert len(calls) == 1
        assert _texts(notes) == [live_session.mood_note("zh-TW", "sad", "voice", 0.7)]
        await _end(world, running)

    asyncio.run(scenario())


def test_reachys_own_voice_is_never_read(world, notes):
    async def scenario():
        relay, running = await _begin(world)
        calls = []
        relay.face, relay.voice = (lambda u_id, since=None: None), _voice_reader("sad", 0.9, calls)
        await _live(world, _sound())                                 # GPT-Live speaks: its echo is loud
        await _speak_into_microphone(world, 2.5)
        assert calls == [] and notes == []
        await _end(world, running)

    asyncio.run(scenario())


def test_the_words_outrank_the_voice_in_the_same_turn(world, notes):
    async def scenario():
        relay, running = await _begin(world)
        relay.face, relay.voice = (lambda u_id, since=None: None), _voice_reader("sad", 0.9)
        await _live(world, _said("我今天好開心"))
        await _speak_into_microphone(world, 1.5)                     # the voice reading comes after the words
        assert notes == [] and relay._mood_held["source"] == "words"
        await _live(world, _sound())
        await _step(world, relay, 3.0)
        assert _texts(notes) == [live_session.mood_note("zh-TW", "happy", "words")]
        patient = [turn for turn in world.db.turns if turn["role"] == "patient"][-1]
        assert (patient["metrics"]["emotion"]["label"], patient["metrics"]["emotion"]["source"]) == ("happy", "words")
        await _end(world, running)

    asyncio.run(scenario())


def test_a_long_sad_sentence_is_told_while_it_is_still_being_said(world, notes, voice_notes):
    async def scenario():
        relay, running = await _begin(world)
        calls = []
        relay.face, relay.voice = (lambda u_id, since=None: None), _voice_reader("sad", 0.8, calls)
        for frame in _frames(QUIET, 1.0) + _frames(LOUD, 2.2):        # still speaking
            world.robot.inbox.put_nowait(frame)
        await _drain(world)
        assert len(calls) == 1 and len(notes) == 1                   # the early reading
        await _speak_into_microphone(world, 0.5)                     # ends the sentence (and adds a short one)
        await _live(world, _said("我的孩子都很忙"))
        await _step(world, relay, 3.0)
        emotion = [turn for turn in world.db.turns if turn["role"] == "patient"][-1]["metrics"]["emotion"]
        assert emotion["voice"]["utterances"] == 1                   # the early copy is left out of the turn
        assert len(notes) == 1
        await _end(world, running)

    asyncio.run(scenario())


def test_a_sad_voice_does_not_replace_happy_words_within_the_hold(world, notes, voice_notes):
    async def scenario():
        relay, running = await _begin(world)
        relay.face, relay.voice = (lambda u_id, since=None: None), _voice_reader("sad", 0.9)
        await _live(world, _said("我今天很開心"))
        await _step(world, relay, 3.0)                               # that turn closes; a new one begins later
        await _speak_into_microphone(world, 1.5)
        assert notes == [] and relay._mood_held["source"] == "words"
        await _step(world, relay, live_session.AFFECT_HOLD_SECONDS)
        await _speak_into_microphone(world, 1.5)                     # the hold is over: the voice may tell it
        assert notes == [] and relay._mood_held["source"] == "voice"  # still an answer owed
        await relay._on_speech()
        assert _texts(notes)[-1] == live_session.mood_note("zh-TW", "sad", "voice", 0.9)
        await _end(world, running)

    asyncio.run(scenario())


def test_by_default_a_sad_voice_is_kept_with_the_turn_but_tells_gpt_live_nothing(world, notes):
    """config.LIVE_VOICE_MOOD_NOTES off (the default, 16 Nov 2026): a note that lands as GPT-Live begins to answer
    cuts the answer off, and the voice's note comes just then, so the voice is only stored."""
    assert config.LIVE_VOICE_MOOD_NOTES is False

    async def scenario():
        relay, running = await _begin(world)
        relay.face, relay.voice = (lambda u_id, since=None: None), _voice_reader("sad", 0.7)
        await _speak_into_microphone(world, 1.5)
        assert notes == [] and len(relay._voice_readings) == 1
        await _live(world, _said("今天天氣怎麼樣"))
        assert notes == []                                           # nor at the start of the turn (with the face)
        await _live(world, _sound())
        await _step(world, relay, 3.0)
        emotion = [turn for turn in world.db.turns if turn["role"] == "patient"][-1]["metrics"]["emotion"]
        assert (emotion["label"], emotion["source"], emotion["v"]) == ("neutral", None, 2)   # never the voice alone
        assert emotion["voice"]["snr_db"] > 30 and emotion["weights"] == {"voice": 1.0}
        assert emotion["missing"] == {"face": "no_session", "voice": None}
        await _end(world, running)

    asyncio.run(scenario())


def test_a_turn_whose_voice_stood_too_little_above_the_noise_keeps_why(world, notes):
    async def scenario():
        relay, running = await _begin(world)
        relay.face, relay.voice = (lambda u_id, since=None: None), _voice_reader("sad", 0.95)
        # The voice stands three times over the floor, then the room's noise rises (a TV turned up): at its end the
        # utterance is under VOICE_SNR_MIN_DB over the floor
        for frame in _frames(100, 3.0) + _frames(600, 1.5) + _frames(340, 0.6):
            world.robot.inbox.put_nowait(frame)
        await _drain(world)
        await _live(world, _said("今天天氣怎麼樣"))
        await _live(world, _sound())
        await _step(world, relay, 3.0)
        emotion = [turn for turn in world.db.turns if turn["role"] == "patient"][-1]["metrics"]["emotion"]
        assert emotion["voice"]["snr_db"] < affect.VOICE_SNR_MIN_DB and emotion["voice"]["top"] == "sad"
        assert (emotion["label"], emotion["weights"], emotion["missing"]["voice"]) == ("neutral", {}, "low_snr")
        await _end(world, running)

    asyncio.run(scenario())


def _voice_at(at, kind, p, utterance):
    """A reading as the relay keeps it (_read_voice): its utterance ended at `at` on the relay's clock."""
    return {**_reading(kind, p, seconds=2.0), "snr_db": 30.0, "at": at, "utterance": utterance, "early": False}


def test_a_turn_and_get_current_emotion_leave_out_the_voice_heard_before_the_turn(world, notes):
    """Review of 16 Nov 2026: every reading since the previous turn counted as the next turn's voice, and the latest
    one was what get_current_emotion pooled: side talk or a TV between two turns too. Both now take only readings of
    the turn's own span (_voice_span: from FACE_LEAD_SECONDS before its first words, as the face)."""
    async def scenario():
        relay, running = await _begin(world)
        relay.face, relay.voice = (lambda u_id, since=None: None), _voice_reader()
        await relay._on_voice(_voice_at(world.clock.now, "sad", 0.95, 1))          # someone else, 10 s before
        world.clock.now += 10.0
        await _live(world, _said("今天天氣怎麼樣"))
        assert relay._mood_context()["voice"] is None                              # not this turn's
        await relay._on_voice(_voice_at(world.clock.now, "happy", 0.9, 2))         # the patient's own utterance
        assert relay._mood_context()["voice"]["utterance"] == 2
        await _step(world, relay, 3.0)
        emotion = [turn for turn in world.db.turns if turn["role"] == "patient"][-1]["metrics"]["emotion"]
        assert emotion["voice"]["utterances"] == 1 and emotion["voice"]["top"] == "happy"
        world.clock.now += 5.0
        await relay._on_voice(_voice_at(world.clock.now, "sad", 0.95, 3))          # side talk after the turn
        assert relay._mood_context()["voice"]["utterance"] == 2                    # still the last turn's voice
        await _end(world, running)

    asyncio.run(scenario())


def test_a_new_stretch_drops_the_voice_heard_while_paused_and_keeps_the_words_that_started_it(companion):
    """Review of 16 Nov 2026: minutes of a TV while GPT-Live was paused all counted as the voice of the patient's next
    turn. A new stretch drops what was heard before its kept audio; the words in that audio still count, though GPT-Live
    transcribes them seconds after they were said (its start, then the kept audio sent first)."""
    async def scenario():
        relay, running = await _start(companion)
        relay.face, relay.voice = (lambda u_id, since=None: None), _voice_reader()
        await relay._on_voice(_voice_at(companion.clock.now, "sad", 0.95, 1))      # a TV while paused
        companion.clock.now += 60.0
        await relay._on_voice(_voice_at(companion.clock.now, "sad", 0.95, 2))
        companion.clock.now += 5.0
        await _speak(companion)                                                    # the patient: a stretch starts
        await relay._starting
        assert relay._voice_readings == [] and relay._voice_last is None
        await relay._on_voice(_voice_at(companion.clock.now + 0.8, "happy", 0.9, 3))   # 「好啊」 ends
        companion.clock.now += 5.0                                                 # GPT-Live's transcript comes late
        await _live(companion, _said("好啊"))
        await _step(companion, relay, live_session.TURN_GAP_SECONDS + 0.1)
        emotion = [turn for turn in companion.db.turns if turn["role"] == "patient"][-1]["metrics"]["emotion"]
        assert emotion["voice"]["utterances"] == 1 and emotion["voice"]["top"] == "happy"
        await _end(companion, running)

    asyncio.run(scenario())


def test_without_a_voice_reader_nothing_is_read(world, notes):
    async def scenario():
        relay, running = await _begin(world)
        relay.face, relay.voice = (lambda u_id, since=None: None), None
        await _speak_into_microphone(world, 1.5)
        assert notes == [] and relay._voice_readings == []
        assert relay._utterances.last_voiced_at is not None          # the energy check still hears the room
        await _live(world, _said("今天天氣怎麼樣"))
        await _step(world, relay, 3.0)
        emotion = [turn for turn in world.db.turns if turn["role"] == "patient"][-1]["metrics"]["emotion"]
        assert emotion["missing"]["voice"] == "model_off"
        await _end(world, running)

    asyncio.run(scenario())
