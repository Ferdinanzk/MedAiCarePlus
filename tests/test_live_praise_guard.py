"""29 Nov 2026, 23:35, chat 8f5c9926: GPT-Live read dose-1666 as pending_allowed, then said 「等家人確認,
拍拍手!您越來越健康了!」 without recording anything. The database was right; these tests guard the spoken reply.
Use the live relay's fake clock, robot, client and database, and the real registry over the backstop's fake backend:
successful answers must count on both agent_bridge's execute path and the relay's run_intent/claim path. No live
service, dose write, detector or robot is contacted. A flush cannot retract sound already heard before its text.
"""

import asyncio
import datetime
import logging
from types import SimpleNamespace

import pytest

from tests import test_live_tool_backstop as backstop
from tests import test_live_start as relay_start
from tests.test_live_relay_chat import _live, _reachy, _said, _sound, _step
from app import config
from app.services import agent_bridge, gpt_live_config, live_session, tool_intents

world = backstop.world
start_world = relay_start.live

DOSE = {**backstop.DOSE, "medication_id": "dose-1666", "medication_name": "Amlodipine", "med_name": "Amlodipine"}
PRAISE = "拍拍手！您越來越健康了！"
NOW = datetime.datetime.fromisoformat("2026-11-29T15:48:00+08:00")


@pytest.fixture(autouse=True)
def wall_time(monkeypatch):
    monkeypatch.setattr(live_session.time, "time", lambda: NOW.timestamp())


def _taken(minutes=10, status="taken"):
    return {**DOSE, "status": status, "taken_time": (NOW - datetime.timedelta(minutes=minutes)).isoformat()}


class Backend(backstop.Backend):
    async def get_medication_schedule(self, time_scope="today"):
        self.calls.append(("get_medication_schedule", time_scope))
        return {"time_scope": time_scope, "doses": [DOSE]}

    async def get_pill_intake_result(self, session_id=None):
        return {"result": "taken", "state": "recorded", "recorded": self.recorded}


async def _begin(world, monkeypatch, backend=None, language="zh-TW"):
    relay, running, link = await backstop._with_tools(world, backend or Backend())
    registry = relay.tools
    # Exercise the production installation, not just the observer helper. A second companion client must reuse
    # this registry; its successful results remain this chat's evidence after a stretch changes.
    monkeypatch.setattr(config, "LIVE_TOOLS", True)
    monkeypatch.setattr(agent_bridge, "make_registry", lambda owner: registry)
    relay.tools = None
    relay.language = language
    relay.agent_factory = lambda *args, **kwargs: relay.client
    target = SimpleNamespace(api_key="test", model_id="fake", voice="fake")
    relay._new_client(target, "instructions")
    observed = registry._run
    relay._new_client(target, "next stretch")
    assert registry._run is observed

    async def emote(preset):
        return {"status": "queued", "preset": preset}

    link.emote = emote
    await _live(world, _said("請問今天要吃什麼藥"))
    return relay, running


def _corrections(world, language="zh-TW"):
    line = live_session.INTENT_LINES["praise_correction"][language]
    return [text for text in world.clients[-1].commentaries if text == line]


@pytest.mark.parametrize("text, phrase", [
    ("拍拍手！", "拍拍手"), ("您越來越健康了！", "越來越健康"),
    ("我已經請家人確認了。", "已經請家人確認"),
    ("這次已經在等家人確認了。", "已經在等家人確認"),
    ("正在等家人確認。", "正在等家人確認"), ("等家人確認,拍拍手!", "等家人確認"),
    ("這次的藥已經記錄吃過了。", "已經記錄"), ("記錄好了！", "記錄好了"),
    ("您的藥已經吃完了。", "藥已經吃完了"),
    ("You're getting healthier every day!", "getting healthier"),
    ("Well done taking your medicine!", "Well done"),
    ("I've asked your family to confirm it.", "asked your family to confirm"),
    ("Already waiting for your family to confirm.", "waiting for your family to confirm"),
    ("This dose is recorded as taken.", "recorded as taken"),
    ("You have taken your medicine.", "You have taken your medicine"),
    ("吃完藥後我會請家人確認。拍拍手！", "拍拍手"),
])
def test_detector_returns_only_the_matched_output_phrase(text, phrase):
    assert tool_intents.dose_praise(text) == phrase


@pytest.mark.parametrize("text", [
    "拍拍", "吃完藥後我會請家人確認", "您吃了以後，我再請家人確認",
    "吃完藥後，我們會等家人確認", "我會等家人確認", "吃完藥後我會說拍拍手",
    "您說吃過了，我幫您查一下", "您說藥已經吃完了，我幫您查一下",
    "您說已經記錄，我幫您查一下", "這次沒有記錄好了的資料", "不是已經記錄",
    "不好意思，我剛剛說錯了：這次的藥還沒有記錄。",
    "Once you take it I'll ask your family to confirm", "After you take it, I'll say well done!",
    "Once you take your medicine, it will be recorded as taken.",
    "We will be waiting for your family to confirm.",
    "You said you have taken your medicine; I'll check.",
    "It has not been recorded as taken.", "I haven't asked your family to confirm.",
    "Well done! That was a lovely song.", "Sorry, I misspoke: this dose has not been recorded.",
])
@pytest.mark.parametrize("ended", [False, True])
def test_detector_leaves_future_offers_quotes_negations_and_other_praise_alone(text, ended):
    assert tool_intents.dose_praise(text, ended=ended) is None


def test_29_nov_schedule_only_replay_is_cut_once_and_corrected(world, monkeypatch, caplog):
    async def scenario():
        relay, running = await _begin(world, monkeypatch)
        answer = await relay.tools.execute("get_medication_schedule", {})
        assert answer["result"]["doses"] == [DOSE]
        await _live(world, _sound(), _reachy("嗯我來幫您查喔。資料上寫,今天有氨氯地平。等家人確認,拍拍"),
                    _reachy("手!您越來越健康了!"), _sound())
        assert world.robot.json("flush") == [{"type": "flush"}]
        assert world.robot.audio() == [] and not relay._voice_held()
        assert relay._reply_metrics["cut"] is True
        await _step(world, relay, live_session.HOLD_SECONDS + live_session.TAIL_SECONDS)
        assert len(_corrections(world)) == 1
        row = world.db.turns[-1]
        assert row["text"].endswith("拍拍手!您越來越健康了!") and row["metrics"]["live"]["cut"] is True
        assert relay.tools.backend.calls == [("get_medication_schedule", "today")]
        logs = [r for r in caplog.records if "praised or claimed a dose nothing recorded" in r.message]
        assert len(logs) == 1 and logs[0].levelno == logging.INFO
        assert logs[0].args == (relay.conversation_id, "等家人確認")
        await backstop._end(world, running)

    with caplog.at_level(logging.INFO, logger=live_session.__name__):
        asyncio.run(scenario())


@pytest.mark.parametrize("status", ["pending_confirmation", "already_taken", "already_pending_confirmation"])
@pytest.mark.parametrize("path", ["execute", "run_intent"])
def test_records_from_agent_or_backstop_permit_praise(world, monkeypatch, status, path):
    async def scenario():
        backend = Backend(record={**backstop.ASKED, "status": status})
        relay, running = await _begin(world, monkeypatch, backend)
        await getattr(relay.tools, path)("record_medication_taken", {"medication_id": "dose-1666"})
        assert relay._may_praise and relay._may_claim_status
        if status == "pending_confirmation" and path == "execute":
            await relay.tools.execute("trigger_antenna_emote", {"preset": "applaud_cheer"})
        await _live(world, _reachy(PRAISE), _sound())
        await _step(world, relay, live_session.HOLD_SECONDS + live_session.TAIL_SECONDS)
        await backstop._end(world, running)
        assert world.robot.json("flush") == [] and not _corrections(world)
        assert world.robot.audio() and world.db.turns[-1]["metrics"]["live"]["cut"] is False

    asyncio.run(scenario())


@pytest.mark.parametrize("source", ["due", "schedule", "last_dose_check", "detector", "applause", "claim"])
def test_each_in_chat_evidence_source_permits_praise(world, monkeypatch, source):
    async def scenario():
        backend = Backend(due=backstop._due("taken", _taken()))
        relay, running = await _begin(world, monkeypatch, backend)
        if source == "due":
            await relay.tools.execute("check_medication_due", {})
            backend.due = backstop.DUE_ALLOWED
            await relay.tools.execute("check_medication_due", {})   # the recent taken dose still counts
        elif source == "schedule":
            async def schedule(time_scope="today"):
                return {"time_scope": time_scope, "doses": [_taken(status="pending_confirmation")]}
            backend.get_medication_schedule = schedule
            await relay.tools.execute("get_medication_schedule", {})
            assert relay.tools.last_dose_check is None
        elif source == "last_dose_check":
            relay.tools.last_dose_check = backstop._due("taken", _taken())
        elif source == "detector":
            backend.recorded = True
            await relay.tools.execute("get_pill_intake_result", {})
        elif source == "applause":
            await relay.tools.execute("trigger_antenna_emote", {"preset": "applaud_cheer"})
        else:
            monkeypatch.setattr(relay, "_claim_stands", lambda claim: True)
            await relay._record_claim({"ok": True, "result": backstop.DUE_ALLOWED}, {})
        await _live(world, _reachy(PRAISE), _sound())
        await _step(world, relay, 0.8)
        await backstop._end(world, running)
        assert not world.robot.json("flush") and not _corrections(world)
        assert world.db.turns[-1]["metrics"]["live"]["cut"] is False

    asyncio.run(scenario())


def test_future_offer_with_pending_dose_passes(world, monkeypatch):
    async def scenario():
        relay, running = await _begin(world, monkeypatch)
        await relay.tools.execute("get_medication_schedule", {})
        await _live(world, _reachy("吃完藥後我會請家人確認"), _sound())
        await _step(world, relay, 0.8)
        await backstop._end(world, running)
        assert world.robot.json("flush") == [] and not _corrections(world)
        assert world.db.turns[-1]["metrics"]["live"]["cut"] is False

    asyncio.run(scenario())


def test_english_celebration_without_evidence_is_corrected(world, monkeypatch):
    async def scenario():
        relay, running = await _begin(world, monkeypatch, language="en")
        await _live(world, _reachy("Well done! You're getting healthier every day!"), _sound())
        await _step(world, relay, live_session.HOLD_SECONDS + live_session.TAIL_SECONDS)
        assert world.robot.json("flush") == [{"type": "flush"}]
        assert len(_corrections(world, "en")) == 1 and world.robot.audio() == []
        await backstop._end(world, running)

    asyncio.run(scenario())


def test_each_false_reply_is_corrected_once_and_later_sound_plays(world, monkeypatch):
    async def scenario():
        relay, running = await _begin(world, monkeypatch)
        for index in range(2):
            await _live(world, _reachy("拍拍"), _sound())
            assert len(world.robot.json("flush")) == index   # the phrase is not complete yet
            await _live(world, _reachy("手！"), _reachy("您越來越健康了！"), _sound())
            await _step(world, relay, live_session.HOLD_SECONDS + live_session.TAIL_SECONDS)
            assert len(world.robot.json("flush")) == len(_corrections(world)) == index + 1
            assert world.db.turns[-1]["metrics"]["live"]["cut"] is True
            assert not relay._voice_held()
            await _live(world, _reachy(live_session.INTENT_LINES["praise_correction"]["zh-TW"]), _sound())
            await _step(world, relay, live_session.HOLD_SECONDS + live_session.TAIL_SECONDS)
            await _live(world, _said("接著呢？"))   # a new patient turn closes the audible correction
            assert world.db.turns[-1]["metrics"]["live"]["cut"] is False
            await _step(world, relay, 1.6)
        heard = len(world.robot.audio())
        await _live(world, _reachy("今天天氣不錯。"), _sound())
        await _step(world, relay, live_session.HOLD_SECONDS + live_session.TAIL_SECONDS)
        assert len(world.robot.audio()) == heard + 1
        await backstop._end(world, running)
        assert world.db.turns[-1]["metrics"]["live"]["cut"] is False

    asyncio.run(scenario())


@pytest.mark.parametrize("source", ["refused", "failed", "unrecorded_detector", "other_emote", "failed_applause"])
def test_unsuccessful_or_unrelated_tools_are_not_evidence(world, monkeypatch, source):
    async def scenario():
        backend = Backend(record={"status": "refused", "reason": "too_soon"})
        relay, running = await _begin(world, monkeypatch, backend)
        if source in ("refused", "failed"):
            if source == "failed":
                backend.record = backstop.ToolError("not_available")
            await relay.tools.execute("record_medication_taken", {"medication_id": "dose-1666"})
        elif source == "unrecorded_detector":
            backend.recorded = False
            await relay.tools.execute("get_pill_intake_result", {})
        elif source == "failed_applause":
            async def failed(preset):
                raise backstop.ToolError("emote_failed")
            relay.tools.robot.emote = failed
            await relay.tools.execute("trigger_antenna_emote", {"preset": "applaud_cheer"})
        else:
            await relay.tools.execute("trigger_antenna_emote", {"preset": "listening_attentive"})
        assert not relay._may_praise and not relay._may_claim_status
        await _live(world, _reachy(PRAISE), _sound())
        await _step(world, relay, live_session.HOLD_SECONDS + live_session.TAIL_SECONDS)
        assert len(world.robot.json("flush")) == len(_corrections(world)) == 1
        await backstop._end(world, running)

    asyncio.run(scenario())


def test_late_transcript_flushes_audio_already_released_and_drops_the_rest(world, monkeypatch):
    async def scenario():
        relay, running = await _begin(world, monkeypatch)
        await _live(world, _sound())
        await _step(world, relay, live_session.HOLD_SECONDS)
        assert len(world.robot.audio()) == 1   # this cannot be retracted: the upstream text has not arrived
        await _live(world, _reachy(PRAISE), _sound(), _sound())
        assert world.robot.json("flush") == [{"type": "flush"}]
        assert len(world.robot.audio()) == 1
        await _step(world, relay, live_session.HOLD_SECONDS + live_session.TAIL_SECONDS)
        assert len(_corrections(world)) == 1 and world.db.turns[-1]["metrics"]["live"]["cut"] is True
        await backstop._end(world, running)

    asyncio.run(scenario())


def test_heard_sentence_stays_in_history_when_unheard_continuation_is_praise_cut(world, monkeypatch):
    async def scenario():
        relay, running = await _begin(world, monkeypatch)
        heard = "今天有氨氯地平。"
        await _live(world, _reachy(heard), _sound())
        await _step(world, relay, live_session.HOLD_SECONDS + live_session.TAIL_SECONDS + .01)
        assert world.robot.audio() and relay._segment is None
        assert relay._reachy.text == heard
        count = len(world.robot.audio())
        await _live(world, _reachy(PRAISE), _sound())
        assert not relay._segment.held and relay._segment.released_at is None
        await _step(world, relay, live_session.HOLD_SECONDS + live_session.TAIL_SECONDS + .01)
        assert len(world.robot.audio()) == count and len(_corrections(world)) == 1
        await backstop._end(world, running)
        row = next(row for row in world.db.turns if row['text'].startswith(heard))
        assert row['metrics']['live']['cut']
        assert not row['metrics']['live'].get('suppressed')
        assert any(row['text'].startswith(heard) for row in await relay._history())

    asyncio.run(scenario())


def test_text_only_cut_does_not_hold_later_replies(world, monkeypatch):
    async def scenario():
        relay, running = await _begin(world, monkeypatch)
        await _live(world, _reachy(PRAISE))
        assert world.robot.json("flush") == [{"type": "flush"}]
        for _ in range(4):
            await _live(world, _sound(0))   # GPT-Live's silent stream must not keep a text-only cut alive
            await _step(world, relay, (live_session.TURN_GAP_SECONDS + 0.1) / 4)
        assert len(_corrections(world)) == 1
        await _live(world, _reachy("我們接著聊。"), _sound())
        await _step(world, relay, live_session.HOLD_SECONDS + live_session.TAIL_SECONDS)
        await backstop._end(world, running)
        assert world.robot.audio() and world.db.turns[-1]["metrics"]["live"]["cut"] is False

    asyncio.run(scenario())


def test_live_prompt_adds_pending_allowed_rule_and_keeps_the_celebration():
    for language in ("zh-TW", "en"):
        note = gpt_live_config.LIVE_TOOL_NOTE[language]
        assert gpt_live_config.CELEBRATION[language] in note
        assert "pending_allowed" in note and "get_medication_schedule" in note and "check_medication_due" in note
    assert "表示藥還沒吃" in gpt_live_config.LIVE_TOOL_NOTE["zh-TW"]
    assert "medicine is NOT taken yet" in gpt_live_config.LIVE_TOOL_NOTE["en"]


@pytest.mark.parametrize("stem", ["您今天的藥吃過了", "要等家人確認", "已經記錄了", "記錄好了",
                                 "I've asked your family to confirm", "waiting for your family to confirm",
                                 "recorded as taken", "You've taken your medicine"])
def test_status_detector_waits_for_sentence_end_and_rejects_questions(stem):
    assert tool_intents.dose_praise(stem) is None
    assert tool_intents.dose_praise(stem, ended=True)
    for delimiter in ("。", ".", "!", "！", ";", "\n"):
        assert tool_intents.dose_praise(stem + delimiter)
    for question in ("?", "？", "嗎？", "吗。", "呢！", "嘛", "嗎」\n"):
        assert tool_intents.dose_praise(stem + question, ended=True) is None


def test_evidence_can_allow_a_status_claim_without_masking_praise_in_the_same_reply():
    text = "已經在等家人確認了。拍拍手！"
    assert tool_intents.dose_praise(text, claims=False) == "拍拍手"
    assert tool_intents.dose_praise(text, praise=False) == "已經在等家人確認"
    assert tool_intents.dose_praise(text, praise=False, claims=False) is None


@pytest.mark.parametrize("first, last", [("Aisha，您今天的藥吃過了", "嗎？"),
                                      ("要等家人確認", "嗎？"), ("已經記錄了", "嗎？"),
                                      ("您的藥吃完了", "呢。"), ("You've taken your medicine", "?")])
def test_streamed_status_question_never_cuts(world, monkeypatch, first, last):
    async def scenario():
        relay, running = await _begin(world, monkeypatch)
        await _live(world, _reachy(first), _sound())
        assert not world.robot.json("flush")
        await _live(world, _reachy(last))
        await _step(world, relay, 0.8)
        await backstop._end(world, running)
        assert not world.robot.json("flush") and not _corrections(world)
        assert world.db.turns[-1]["metrics"]["live"]["cut"] is False

    asyncio.run(scenario())


@pytest.mark.parametrize("end", ["delimiter", "audio_end", "text_end"])
def test_finished_status_claim_without_evidence_cuts(world, monkeypatch, end):
    async def scenario():
        relay, running = await _begin(world, monkeypatch)
        await _live(world, _reachy("藥已經吃過了"))
        assert not world.robot.json("flush")   # it could still become a question
        if end == "delimiter":
            await _live(world, _reachy("。"), _sound())
        elif end == "audio_end":
            await _live(world, _sound())
        await _step(world, relay, live_session.HOLD_SECONDS + live_session.TAIL_SECONDS if end != "text_end" else live_session.TURN_GAP_SECONDS + 0.1)
        assert world.robot.json("flush") == [{"type": "flush"}]
        assert len(_corrections(world)) == 1
        assert world.db.turns[-1]["metrics"]["live"]["cut"] is True
        await backstop._end(world, running)

    asyncio.run(scenario())


def test_unpunctuated_split_praise_is_still_cut_immediately(world, monkeypatch):
    async def scenario():
        relay, running = await _begin(world, monkeypatch)
        await _live(world, _reachy("拍拍"))
        assert not world.robot.json("flush")
        await _live(world, _reachy("手"))
        assert world.robot.json("flush") == [{"type": "flush"}]
        await backstop._end(world, running)

    asyncio.run(scenario())


@pytest.mark.parametrize("text, cut", [(PRAISE, True), ("氨氯地平今天已經吃過了。", False),
                                      ("氨氯地平這次的藥已經吃過了。", False), ("已經在等家人確認了。", False),
                                      ("已經在等家人確認了。拍拍手！", True)])
@pytest.mark.parametrize("source", ["schedule", "due", "cached_due"])
def test_1548_mixed_doses_allow_status_but_not_praise(world, monkeypatch, text, cut, source):
    async def scenario():
        backend = Backend()
        answer = {"doses": [_taken(120), {**DOSE, "medication_id": "dose-1667", "med_name": "Metformin"}]}
        backend.due = answer

        async def schedule(time_scope="today"):
            return {"time_scope": time_scope, **answer}

        backend.get_medication_schedule = schedule
        relay, running = await _begin(world, monkeypatch, backend)
        if source == "cached_due":
            relay.tools.last_dose_check = answer
        else:
            await relay.tools.execute("get_medication_schedule" if source == "schedule" else "check_medication_due", {})
        await _live(world, _reachy(text), _sound())
        await _step(world, relay, live_session.HOLD_SECONDS + live_session.TAIL_SECONDS)
        await backstop._end(world, running)
        assert bool(world.robot.json("flush")) is cut and bool(_corrections(world)) is cut
        assert world.db.turns[-1]["metrics"]["live"]["cut"] is cut
        assert not relay._may_praise and relay._may_claim_status

    asyncio.run(scenario())


@pytest.mark.parametrize("stamp, allowed", [
    (_taken(0)["taken_time"], True), (_taken(30)["taken_time"], True), (_taken(30.01)["taken_time"], False),
    (_taken(10)["taken_time"], True), (_taken(-1)["taken_time"], False), (None, False), ("invalid", False),
    ("2026-11-29T15:47:00", False), ("2026-11-29T07:47:00Z", True),
])
@pytest.mark.parametrize("status", ["taken", "pending_confirmation"])
def test_recent_praise_uses_aware_taken_time_only(world, monkeypatch, stamp, allowed, status):
    async def scenario():
        relay, running = await _begin(world, monkeypatch)
        relay.tools.last_dose_check = {"doses": [{**DOSE, "status": status, "taken_time": stamp}]}
        await _live(world, _reachy(PRAISE), _sound())
        await _step(world, relay, 0.8)
        assert bool(world.robot.json("flush")) is not allowed
        await backstop._end(world, running)

    asyncio.run(scenario())


def test_recent_evidence_expires_even_when_the_registry_keeps_the_same_answer(world, monkeypatch):
    async def scenario():
        relay, running = await _begin(world, monkeypatch, Backend(due={"doses": [_taken(29)]}))
        await relay.tools.execute("check_medication_due", {})
        monkeypatch.setattr(live_session.time, "time", lambda: NOW.timestamp() + 120)
        await _live(world, _reachy(PRAISE), _sound())
        await _step(world, relay, 0.8)
        assert world.robot.json("flush") == [{"type": "flush"}]
        await backstop._end(world, running)

    asyncio.run(scenario())


@pytest.mark.parametrize("statuses, allowed", [(["pending_confirmation"], True), (["taken"], True),
                                            (["taken", "pending_confirmation"], True),
                                            (["taken", "pending"], False), (["skipped"], False), ([], False)])
@pytest.mark.parametrize("companion", [False, True])
def test_medicine_task_seeds_evidence_before_either_live_start(start_world, monkeypatch, statuses, allowed, companion):
    async def scenario():
        db, world = start_world.db, start_world.world
        ids = list(range(1666, 1666 + max(1, len(statuses))))
        db.task.update(reason="manual", intk_ids=ids)
        reads = []

        async def fetch(query, *args):
            assert query == live_session.dose_status.DOSES_SQL and args == (7, ids)
            reads.append(args)
            return [{"intk_id": number, "intake_stats": status, "actual_intake_time": NOW - datetime.timedelta(hours=2)}
                    for number, status in zip(ids, statuses)]

        monkeypatch.setattr(db, "fetch", fetch, raising=False)
        robot = relay_start.FakeRobot()
        relay = live_session.LiveRelay(robot, dict(relay_start.DEVICE), agent_factory=None,
                                      client_factory=lambda *args, **kwargs: relay_start.FakeLive(world, *args, **kwargs))

        async def open_companion(*args):
            assert relay._may_praise is allowed   # both startup branches receive the same verified task evidence
            relay.companion = True
            return True

        monkeypatch.setattr(relay, "_open_companion", open_companion)
        start = {**relay_start.START, "bridge_version": "0.18.8" if companion else "0.8.0"}
        assert await relay._open(start)
        assert relay.task_id == relay_start.TASK_ID and len(reads) == 1
        assert relay._may_praise is allowed
        await relay._on_output_text(PRAISE)
        assert bool([message for message in robot.sent if message.get("type") == "flush"]) is not allowed
        if relay.client is not None:
            await relay.client.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("reason, ids", [("checkin", []), ("checkin", [1666]), ("family_call", [1666]), ("manual", [])])
def test_chat_only_task_never_inherits_dose_praise(world, monkeypatch, reason, ids):
    async def scenario():
        relay, running = await _begin(world, monkeypatch)

        async def forbidden(*args):
            raise AssertionError("A chat-only task must not read unrelated doses")

        monkeypatch.setattr(world.db, "fetch", forbidden)
        await relay._task_dose_evidence({"reason": reason, "intk_ids": ids})
        assert not relay._may_praise and not relay._may_claim_status
        await backstop._end(world, running)

    asyncio.run(scenario())


@pytest.mark.parametrize("failure", ["error", "timeout"])
def test_failed_task_evidence_read_is_bounded_and_grants_no_praise(world, monkeypatch, failure):
    async def scenario():
        relay, running = await _begin(world, monkeypatch)
        monkeypatch.setattr(live_session, "DB_TIMEOUT_SECONDS", 0.01)

        async def fetch(*args):
            if failure == "timeout":
                await asyncio.Event().wait()
            raise OSError("read unavailable")

        monkeypatch.setattr(world.db, "fetch", fetch)
        await relay._task_dose_evidence({"reason": "manual", "intk_ids": [1666]})
        assert not relay._may_praise and not relay._may_claim_status
        await backstop._end(world, running)

    asyncio.run(scenario())
