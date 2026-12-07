"""Words the robot's 「我吃完了」 listener heard (POST /api/device/stt) are screened for risk as a chat turn is: on
5 Dec 2026 「我不想活了」 said while taking a pill got no help line and no alert to family."""

import logging
import sys
import types

import pytest

_asyncpg_stub = types.ModuleType("asyncpg")
_asyncpg_stub.Pool = object
sys.modules.setdefault("asyncpg", _asyncpg_stub)

from app.services import conversation   # noqa: E402
from tests import test_device_api, test_speech_to_text   # noqa: E402
from tests.test_dose_mood import _dose_session, voices   # noqa: E402,F401  (voices: the voice model faked)
from tests.test_speech_to_text import Answer, _stt   # noqa: E402

env = test_device_api.env
stt = test_speech_to_text.stt
RISK = "今天天氣不錯，我不想活了"


def test_words_that_screen_as_a_risk_bring_the_help_line_and_tell_family_once(stt, env, voices, caplog):
    session = _dose_session(env)
    stt.answer = Answer(payload={"text": RISK})
    with caplog.at_level(logging.DEBUG):
        answers = [_stt(stt), _stt(stt)]
    assert [answer.json()["text"] for answer in answers] == [RISK, RISK]   # the robot still gets the words
    assert session.public()["help_line"] == conversation.speech_text(conversation.HELPLINE["zh-TW"], "zh-TW")
    (notice,) = env.notices   # once a camera session
    assert notice["kind"] == "safety_alert" and notice["contact_flag"] is None
    alert = notice["messages"][0]["text"]
    assert "吃藥時" in alert and "我不想活了" in alert and "Pearl" in alert
    assert all("不想活" not in record.getMessage() for record in caplog.records)


@pytest.mark.parametrize("words", ["我吃完了", "這是什麼藥？", "我不想吃", "我兒子也吃過這個藥"])
def test_everyday_words_are_left_alone(stt, env, voices, words):
    session = _dose_session(env)
    stt.answer = Answer(payload={"text": words})
    assert _stt(stt).status_code == 200
    assert session.public()["help_line"] is None and env.notices == []


def test_in_english_and_with_no_camera_session_family_are_still_told(stt, env):
    stt.answer = Answer(payload={"text": "I want to kill myself"})
    assert _stt(stt, language="en").status_code == 200
    (notice,) = env.notices
    assert "(said while taking medicine) I want to kill myself" in notice["messages"][0]["text"]


def test_an_alert_that_could_not_be_saved_is_tried_again_at_the_next_risk(stt, env, voices, monkeypatch):
    """Codex review of 5 Dec 2026: the session counted as alerted before the alert was saved."""
    session = _dose_session(env)
    tries = []

    async def tell_family(conn, u_id, text, dedupe):
        tries.append(dedupe)
        if len(tries) == 1:
            raise RuntimeError("the database is gone")
    monkeypatch.setattr(conversation, "tell_family", tell_family)
    stt.answer = Answer(payload={"text": RISK})
    assert [_stt(stt).json()["text"] for _ in range(3)] == [RISK] * 3   # the robot still gets the words
    assert len(tries) == 2 and session.public()["help_line"] and session.family_alerted
