"""A turn robot app 0.18.4 capped (review of 16 Nov 2026): the robot hands a turn over once 15 s have passed while its
words are still being decoded ("capped": true in the turn's robot metrics) and sends the rest as the next turn, so
「我不想」 and 「活了」 arrive as two turns the keyword screen read one by one. The server screens the next turn's words
joined to the capped turn's (api_device._answer_turn, _turn_after_web_end): a match takes the keyword path. The device
API over tests/test_conversation.py's fake database."""

import pytest

from app.routers import api_device
from app.services import conversation
from tests import test_conversation
from tests.test_conversation import _eventually, _start, _turn, _web

robot = test_conversation.robot   # the fixture, registered here too


@pytest.fixture(autouse=True)
def no_kept_turns(monkeypatch):
    monkeypatch.setattr(api_device, "_capped_turns", {})


def _capped_turn(robot, cid, text):
    return robot.client.post(f"/api/device/conversations/{cid}/turn",
                             json={"text": text, "metrics": {"stt_ms": 13000, "capped": True}})


def test_words_cut_by_the_robots_cap_are_screened_together():
    assert conversation.screen("我不想") is None and conversation.screen("活了") is None
    assert conversation.screen("我不想 活了") == "self_harm"   # as the robot joins its own segments


def test_the_rest_of_a_capped_turn_takes_the_keyword_path(robot):
    cid = _start(robot)["conversation_id"]
    first = _capped_turn(robot, cid, "我不想").json()
    assert first["risk"] is False and first["end"] is False   # nothing to find in the cut words alone
    body = _turn(robot, cid, "活了").json()
    assert (body["risk"], body["end"], body["reply"]) == (True, True, conversation.HELPLINE["zh-TW"])
    patients = [turn for turn in robot.db.turns if turn["role"] == "patient"]
    assert [(turn["text"], turn["flagged"]) for turn in patients] == [("我不想", True), ("活了", True)]
    assert robot.db.turns[-1]["metrics"]["server"]["risk_source"] == "keyword"
    assert len(robot.prompts) == 1 and len(robot.checks) == 1   # the joined words never reach a model
    (alert,) = robot.alerts
    assert "「我不想 活了」" in alert["messages"][0]["text"]       # family read the words as they were said
    assert robot.db.conversations[cid]["risk_flag"] is True


def test_without_the_cap_each_turn_is_screened_alone_as_before(robot):
    cid = _start(robot)["conversation_id"]
    _turn(robot, cid, "我不想")
    body = _turn(robot, cid, "活了").json()
    assert body["risk"] is False and robot.alerts == []          # the model's check (none here) judges the history


def test_a_turn_capped_twice_joins_all_its_parts(robot):
    cid = _start(robot)["conversation_id"]
    _capped_turn(robot, cid, "我")
    assert _capped_turn(robot, cid, "不想").json()["risk"] is False
    assert _turn(robot, cid, "活了").json()["risk"] is True
    assert [turn["flagged"] for turn in robot.db.turns if turn["role"] == "patient"] == [True, True, True]
    assert "「我 不想 活了」" in robot.alerts[0]["messages"][0]["text"]


def test_only_the_next_turn_is_joined_and_only_while_fresh(robot, monkeypatch):
    cid = _start(robot)["conversation_id"]
    _capped_turn(robot, cid, "我不想")
    _turn(robot, cid, "去散步")                                   # the next turn reads the capped one, once
    assert _turn(robot, cid, "活了").json()["risk"] is False
    monkeypatch.setattr(api_device, "CAPPED_JOIN_SECONDS", -1.0)   # every kept turn is too old now
    _capped_turn(robot, cid, "我不想")
    assert _turn(robot, cid, "活了").json()["risk"] is False and robot.alerts == []


def test_after_a_web_end_the_rest_of_a_capped_turn_still_gets_the_help_line(robot, monkeypatch):
    web = _web(robot, monkeypatch)
    cid = _start(robot)["conversation_id"]
    _capped_turn(robot, cid, "我不想")
    assert web.post("/api/reachy/checkin/end", json={"conversation_id": cid}).json() == {"ended": True, "live": False}
    assert _eventually(lambda: robot.db.conversations[cid]["summary"] is not None)
    answer = _turn(robot, cid, "活了")
    assert answer.status_code == 200, answer.text
    assert (answer.json()["risk"], answer.json()["end"]) == (True, True)
    assert robot.db.turns[-1]["metrics"]["server"]["risk_source"] == "keyword"
    assert [(turn["text"], turn["flagged"]) for turn in robot.db.turns if turn["role"] == "patient"] == [
        ("我不想", True), ("活了", True)]
    (alert,) = robot.alerts
    assert "「我不想 活了」" in alert["messages"][0]["text"]
