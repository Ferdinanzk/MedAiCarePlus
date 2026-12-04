"""The dose's mood from face, voice and words on the device routes (16 Nov 2026): a robot's request or event for the
dose of its live camera session gets the server's face reading (family's LINE line, face only) and the fused mood
(the app only); the 「我吃完了」 listener's segments on /api/device/stt add the voice and the words to that dose's
session, as labels and numbers only."""

import asyncio
import logging
import sys
import time
import types

import pytest

_asyncpg_stub = types.ModuleType("asyncpg")
_asyncpg_stub.Pool = object
sys.modules.setdefault("asyncpg", _asyncpg_stub)

from app import config   # noqa: E402
from app.routers import api_device   # noqa: E402
from app.services import (consent_service, dose_confirmation, dose_emotion, dose_event, dose_report,   # noqa: E402
                          voice_emotion)
from app.services.emotion_service import LABELS   # noqa: E402
from tests import test_device_api, test_speech_to_text   # noqa: E402
from tests.test_device_api import TASK_ID   # noqa: E402
from tests.test_speech_to_text import ONE_SECOND, Answer, _stt   # noqa: E402

env = test_device_api.env   # the harnesses' fixtures, registered here too
stt = test_speech_to_text.stt
SAD_WORDS = "我吃完了，可是我好難過"
READING = {"probs": {"sad": 0.7, "worried": 0.05, "happy": 0.05, "angry": 0.05, "neutral": 0.1, "other": 0.05},
           "top": "sad", "confidence": 0.7, "seconds": 1.0, "ms": 380, "snr_db": 24.0}


def _probs(winner, score=0.7):
    rest = (1.0 - score) / (len(LABELS) - 1)
    return {name: (score if name == winner else rest) for name in LABELS}


def _dose_session(env, intk_id=101, faces=8, winner="sad"):
    """The robot's camera session for the dose, with `faces` clear faces scored in the last seconds."""
    response = env.robot.post("/api/device/monitor/start", json={"mode": "dose", "intk_id": intk_id,
                                                                 "task_id": TASK_ID})
    assert response.status_code == 200
    (session,) = [s for s in env.registry.sessions.values() if not s.ended]
    now = time.monotonic()
    for i in range(faces):
        dose_emotion.add_sample(session, now - 5.0 + i * 0.5, _probs(winner), False, "server")
    return session


@pytest.fixture
def hearing(env, monkeypatch):
    """The patient's robot_microphone consent is current too (env's consent has only core and robot_camera)."""
    consents = {**test_device_api.CONSENT,
                "robot_microphone": {"granted": True, "terms_version": config.TERMS_VERSION}}

    async def get_state(u_id):
        return consents
    monkeypatch.setattr(consent_service, "get_state", get_state)
    return consents


@pytest.fixture
def voices(monkeypatch):
    """voice_emotion.read faked: each call is recorded and answers READING (or what `answer` holds)."""
    w = types.SimpleNamespace(calls=[], answer=READING)

    async def read(pcm):
        w.calls.append(len(pcm))
        return w.answer
    monkeypatch.setattr(voice_emotion, "read", read)
    return w


# ── the robot's request and event ──

def test_a_request_gets_the_servers_face_reading_when_the_robot_scored_none(env, hearing):
    """16 Nov 00:36: the robot's summary had no face sample, the server's session had 56. Family's line now comes from
    the server's reading; the fused mood is kept in the evidence for the app."""
    session = _dose_session(env)
    robot = {"intk_id": 101, "samples": 0, "modalities": {"face": 0, "speech": 1, "text": 1}, "compute": "laptop",
             "voice": {"n": 1, "top": "sad", "confidence": 0.6, "probabilities": _probs("sad", 0.6)}}
    response = env.robot.post(f"/api/device/tasks/{TASK_ID}/confirmation",
                              json={"intk_id": 101, "source": "patient_claim",
                                    "evidence": {"said_done": True, "emotion": robot,
                                                 "emotion_face": {"top": "happy", "confidence": 1.0},
                                                 "mood": {"label": "happy", "confidence": 1.0, "sources": []}}})
    assert response.status_code == 200
    evidence = env.confirmations[-1]["evidence"]
    face = evidence["emotion_face"]
    assert face["top"] == "sad" and face["source"] == "server_face" and face["basis"] == "session"
    assert face["uncertain"] is False and face["mostly_occluded"] is False and face["basis_samples"] == 8
    assert evidence["mood"] == {"label": "sad", "confidence": pytest.approx(1 - 0.3 * (1 - 0.5 * 0.6), abs=1e-3),
                                "sources": ["face", "voice"]}           # the robot's voice strengthens the face
    assert evidence["emotion"] == robot and evidence["said_done"] is True
    assert session.robot_mood == robot                                  # kept for the dose's result
    # The LINE request is made from this evidence: the face alone, in the unchanged words.
    details = {"patient": "阿嬤", "meds": "Allegra", "slot": "00:15", "notes_zh": [], "notes_en": []}
    text, _ = dose_confirmation._request_messages(details, "patient_claim", "conf-1", 34, evidence=evidence)
    assert "😟 情緒：鏡頭判斷當時看起來難過（可能性 70%），請多關心" in text["text"]


def test_a_request_for_another_dose_or_without_a_session_keeps_the_robots_evidence(env):
    response = env.robot.post(f"/api/device/tasks/{TASK_ID}/confirmation",
                              json={"intk_id": 101, "source": "patient_claim",
                                    "evidence": {"emotion": {"top": "sad", "confidence": 0.7},
                                                 "emotion_face": {"top": "sad", "confidence": 0.9}}})
    assert response.status_code == 200
    assert env.confirmations[-1]["evidence"] == {"emotion": {"top": "sad", "confidence": 0.7},
                                                 "video": "none:no_consent"}   # a robot never supplies the server's
    session = _dose_session(env, intk_id=101)
    assert env.robot.post(f"/api/device/tasks/{TASK_ID}/confirmation",
                          json={"intk_id": 102, "source": "uncertain_detection"}).status_code == 200
    assert "emotion_face" not in env.confirmations[-1]["evidence"] and session.robot_mood is None
    # A session that scored no face adds nothing for family; the robot's voice alone never makes a mood.
    session.emotion_samples.clear()
    session.emotion_totals.update(dose_emotion.new_totals())
    voice_only = {"samples": 0, "voice": {"n": 3, "top": "sad", "confidence": 0.95,
                                          "probabilities": _probs("sad", 0.95)}}
    assert env.robot.post(f"/api/device/tasks/{TASK_ID}/confirmation",
                          json={"intk_id": 101, "source": "patient_claim",
                                "evidence": {"emotion": voice_only}}).status_code == 200
    assert "emotion_face" not in env.confirmations[-1]["evidence"] and "mood" not in env.confirmations[-1]["evidence"]


def test_without_the_microphone_consent_a_request_keeps_the_face_alone(env):
    """Review of 16 Nov 2026: the request's evidence.mood was fused from the voice and the words, and the robot's own
    voice and words summaries were stored as sent, whatever the robot_microphone consent (env's has none). Now both
    are kept only while it is current, as the dose's row is (dose_emotion.finalize); the face stays."""
    session = _dose_session(env)
    dose_emotion.add_words(session, time.monotonic(), "sad")            # heard before the consent was withdrawn
    robot = {"samples": 0, "voice": {"n": 1, "top": "sad", "confidence": 0.9, "probabilities": _probs("sad", 0.9)},
             "words": {"n": 1, "top": "sad", "confidence": 0.8}, "modalities": {"face": 0, "speech": 1, "text": 1}}
    assert env.robot.post(f"/api/device/tasks/{TASK_ID}/confirmation",
                          json={"intk_id": 101, "source": "patient_claim",
                                "evidence": {"emotion": robot}}).status_code == 200
    evidence = env.confirmations[-1]["evidence"]
    assert evidence["emotion"] == {"samples": 0, "modalities": {"face": 0, "speech": 1, "text": 1}}
    assert evidence["mood"]["sources"] == ["face"] and evidence["emotion_face"]["top"] == "sad"
    assert "voice" not in session.robot_mood and "words" not in session.robot_mood
    # without a session for the dose the robot's summary is stripped the same way
    assert env.robot.post(f"/api/device/tasks/{TASK_ID}/confirmation",
                          json={"intk_id": 102, "source": "uncertain_detection",
                                "evidence": {"emotion": robot}}).status_code == 200
    assert "voice" not in env.confirmations[-1]["evidence"]["emotion"]


def test_a_failing_mood_never_fails_the_request(env, monkeypatch, caplog):
    _dose_session(env)

    def broken(state, now=None):
        raise RuntimeError("boom")
    monkeypatch.setattr(dose_emotion, "snapshot", broken)
    with caplog.at_level("ERROR", logger=api_device.log.name):
        assert env.robot.post(f"/api/device/tasks/{TASK_ID}/confirmation",
                              json={"intk_id": 101, "source": "patient_claim"}).status_code == 200
    assert "emotion_face" not in env.confirmations[-1]["evidence"] and "could not be read" in caplog.text


@pytest.fixture
def reports(monkeypatch):
    scheduled = []

    def schedule(u_id, *, delay=0.0, **fields):
        scheduled.append({"u_id": u_id, **fields})
        return asyncio.get_running_loop().create_future()
    monkeypatch.setattr(dose_event, "schedule", schedule)
    return scheduled


def test_a_watch_event_uses_the_servers_face_for_family(env, reports):
    session = _dose_session(env)
    robot = {"top": "neutral", "confidence": 0.5, "samples": 1, "fused_samples": 0}
    assert env.robot.post(f"/api/device/tasks/{TASK_ID}/event",
                          json={"intk_id": 101, "outcome": "not_seen",
                                "evidence": {"emotion": robot}}).status_code == 200
    emotion = reports[-1]["emotion"]
    assert emotion["top"] == "sad" and emotion["source"] == "server_face" and session.robot_mood == robot
    text = dose_event.message_text(patient="A", kind="watch", medication_name="X", verification=None,
                                   intake="not_seen", confidence=None, event_time="00:28", needs_review=True,
                                   emotion=emotion, video="none")
    assert "看起來難過（可能性 70%）" in text
    # Another dose's event keeps the robot's own reading.
    assert env.robot.post(f"/api/device/tasks/{TASK_ID}/event",
                          json={"intk_id": 102, "outcome": "patient_left",
                                "evidence": {"emotion": robot}}).status_code == 200
    assert reports[-1]["emotion"] == robot


# ── the 「我吃完了」 listener's segments ──

def test_a_segment_during_a_dose_adds_its_voice_and_words_to_the_dose(stt, env, voices, caplog):
    session = _dose_session(env)
    stt.answer = Answer(payload={"text": SAD_WORDS})
    with caplog.at_level(logging.DEBUG):
        response = _stt(stt)
    assert response.status_code == 200 and response.json()["text"] == SAD_WORDS   # the robot's answer is unchanged
    assert voices.calls == [len(ONE_SECOND)]
    ((_, probabilities, seconds, snr),) = session.voice_samples
    assert probabilities["sad"] == 0.7 and seconds == 1.0 and snr == 24.0
    assert [label for _, label in session.words_samples] == ["sad"]
    # Never the words, the audio or a mood label in the logs.
    for record in caplog.records:
        message = record.getMessage()
        assert SAD_WORDS not in message and "難過" not in message and "sad" not in message
    # The dose's mood now hears them; family's line still reads the face alone.
    mood = dose_emotion.modalities(session, dose_emotion.snapshot(session))
    assert mood["fused"]["sources"] == ["face", "voice", "words"]
    assert mood["voice"]["from"] == ["server"] and mood["words"]["from"] == ["server"]


@pytest.mark.parametrize("text", ["", "  "])
def test_a_segment_that_transcribed_to_nothing_is_no_words_reading(stt, env, voices, text):
    """Review of 16 Nov 2026: a cough or noise segment that transcribed to '' was a confident neutral words reading
    (affect.detect('') is None, which add_words takes for neutral), so three of them hid one 「好難過」."""
    session = _dose_session(env)
    stt.answer = Answer(payload={"text": text})
    assert _stt(stt).status_code == 200
    assert len(session.voice_samples) == 1 and session.words_samples == []   # the voice is still read


def test_a_failed_transcript_still_reads_the_voice_but_no_words(stt, env, voices):
    session = _dose_session(env)
    stt.answer = Answer(status_code=500)
    assert _stt(stt).status_code == 502
    assert len(session.voice_samples) == 1 and session.words_samples == []


@pytest.mark.parametrize("case", ["no_session", "observe", "result_written", "ended", "no_model"])
def test_segments_join_only_the_patients_live_dose_session(stt, env, voices, case):
    session = None
    if case == "observe":
        assert env.robot.post("/api/device/monitor/start", json={"mode": "observe"}).status_code == 200
        (session,) = [s for s in env.registry.sessions.values() if not s.ended]
    elif case in ("result_written", "ended", "no_model"):
        session = _dose_session(env)
        if case == "result_written":
            session.dose_emotion_done = True
        elif case == "ended":
            session.ended = True
        else:
            voices.answer = None   # no voice model on this laptop: the words still count
    stt.answer = Answer(payload={"text": SAD_WORDS})
    assert _stt(stt).status_code == 200
    if case == "no_model":
        assert session.voice_samples == [] and len(session.words_samples) == 1
        return
    assert voices.calls == []
    if session is not None:
        assert session.voice_samples == [] and session.words_samples == []
