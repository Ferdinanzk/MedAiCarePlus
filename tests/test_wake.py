"""The wake call (services/wake.py, 16 Nov 2026, test only): 小慈 talks when someone says its name with nobody in the
camera's view.

- the name: one list (services/reachy_names.py) for the confirm step (attention.has_name), tool_intents and
  current_time; SenseVoice's spellings of Reachy and Reachy Mini pass, the sound-alikes stay out; after the spotter's
  小慈 also a call that sounds like it (attention.confirm_name: the user's own calls, 17 Nov 2026); the spotter's
  keywords (four tones of 小慈, no label with a space);
- wake.py: what comes with the name (has_request), the limiter, the kept utterance and the answers, confirm (with the
  keyword screen);
- POST /api/device/wake: its checks in order, the task it queues, a retried request (one still being answered too),
  the limiter (counted before SenseVoice runs), a failed name check, never a word logged, a risk kept on the task;
- reachy_tasks: the wake task's detail, the payload's wake, the robot's status details never dropping or setting it, a
  lapsed wake lease aborted, the wake call leased first among check-ins;
- the heartbeat's wake_call, also on stop_all;
- the live relay: a wake chat opens with ack for a request, otherwise wake_ack, and starts from the kept words;
  camera first and the face rule waived only until the camera's first sighting, the chat's first pause or WAKE_WAIVER_SECONDS
  without a stretch, case A only on a confirmed name (said twice too) and only while the switch is on, every safety
  layer still on (risky wake words start no stretch; words a failed start never sent are stored and judged);
- the text chat's opening for a wake task, and the words said with the name in it.
"""

import asyncio
import json
import logging
import sys
import threading
import types
import uuid
from datetime import timedelta

import numpy as np
import pytest
from fastapi.testclient import TestClient

_asyncpg_stub = types.ModuleType("asyncpg")
_asyncpg_stub.Pool = object
sys.modules.setdefault("asyncpg", _asyncpg_stub)

from app import config  # noqa: E402
from app.config import DEVICE_PORT  # noqa: E402
from app.routers import api_device  # noqa: E402
from app.services import (ai_settings, attention, consent_service, conversation, current_time,  # noqa: E402
                          family_call, live_session, reachy_names, reachy_tasks, side_talk, tool_intents, voice_lines,
                          wake)
from app.services.attention import ENGAGED, SIDE, AttentionGate, Look  # noqa: E402
from app.services.device_auth import get_device, get_device_for_heartbeat  # noqa: E402
from tests.test_conversation import _eventually  # noqa: E402
from tests.test_conversation import _start as _text_start  # noqa: E402
from tests.test_conversation import robot  # noqa: E402,F401 (a fixture)
from tests.test_live_attention import FACING, SIDE_RISK, AttentionDB, FakeSide, _mic, gated  # noqa: E402,F401
from tests.test_live_companion import (DEVICE, HELP_CLIP, NOT_SEEN, REPEAT_CLIP, START, _live, _over,  # noqa: E402
                                       _pcm, _said, _settle, _sound, _speak, _step, cold_start,  # noqa: F401
                                       companion, safe, world)  # noqa: F401
from tests.test_live_relay_chat import TASK_ID  # noqa: E402
from tests.test_live_safety import _blocked  # noqa: E402
from tests.test_reachy_tasks import DEVICE as TASK_DEVICE  # noqa: E402
from tests.test_reachy_tasks import T0, run  # noqa: E402
from tests.test_reachy_tasks import db  # noqa: E402,F401 (a fixture)

NO_FACE = Look(faces=0, patient=False, yaw=None, width=None, age=0.2)
ACK = voice_lines.line_text("wake_ack", "zh-TW")


class Clock:
    def __init__(self, now=1000.0):
        self.now = now

    def __call__(self):
        return self.now


def _utterance(seconds: float, level: int = 900) -> bytes:
    return np.full(int(16000 * seconds), level, dtype="<i2").tobytes()


class FakeModels:
    """side_talk.Models as the wake call reads it: `words` (SenseVoice there) and transcribe, which answers `text`
    and counts what it heard."""

    def __init__(self, text="", words=True):
        self.text, self.words, self.heard = text, words, []

    def transcribe(self, samples):
        self.heard.append(len(samples))
        return {"text": self.text, "lang": "zh", "emotion": "NEUTRAL", "event": "Speech", "ms": 12}


# ── the name: one list, SenseVoice's spellings, the sound-alikes, the spotter's keywords ─────────────────────────────

# What SenseVoice wrote for 6 "Reachy Mini" clips and the zh-TW "Reachy，你在嗎" (measured 16 Nov 2026), the same
# glued to a Chinese character, and the forms tool_intents and current_time already took from GPT-Live
SENSEVOICE_REACHY = ["Richi Min", "Regy Min", "Rachie many", "Rachie Min", "Ricie Minnie", "Rachie,你在吗",
                     "Rachie你在吗", "Reachy Mini, are you there?"]
GPT_LIVE_FORMS = ["瑞奇，你好", "瑞希你在嗎", "Rishi, hello", "Richy, what time is it?"]


@pytest.mark.parametrize("text", SENSEVOICE_REACHY + GPT_LIVE_FORMS)
def test_the_confirm_step_takes_reachy_and_reachy_mini_as_they_are_written(text):
    assert attention.has_name(text)


@pytest.mark.parametrize("text", ["小词典在哪里？", "这个要消磁。", "日系的料理很好吃。", "日期是什么时候？", "Rachel is here.",
                                  "Richard called.", "a regular day", "I can't reach the shelf.", "迷你冰箱", "mini fridge",
                                  "Merci beaucoup.", "Henrici called."])   # a word that only ends in a name form
def test_the_sound_alikes_stay_out(text):
    assert not attention.has_name(text)


def test_one_name_list_for_the_confirm_step_tool_intents_and_current_time():
    for form in reachy_names.CHINESE + reachy_names.LATIN:
        assert attention.has_name(form), form
        assert tool_intents._CALL_NAME.fullmatch(form), form
        assert tool_intents.NAME_LEAD.sub("", f"{form} 你好").strip() == "你好", form
    assert tool_intents.claims_intake("瑞奇，我吃完藥了") and tool_intents.claims_intake("Regy, I took my medicine")
    # current_time drops the call name around the place asked about
    assert current_time.resolve("Regy, Tokyo") == current_time.resolve("Tokyo") == ("ok", "Asia/Tokyo")


def test_the_spotter_has_four_tones_of_xiaoci_and_no_label_has_a_space():
    """A label with a space ('@Reachy Mini') fails to load and turns off all name spotting; a 'Reachy Mini' keyword
    beside 'Reachy' never reports (measured 16 Nov 2026): Reachy Mini rides on its Reachy start. 小慈 has a line per
    tone of cí plus the user-requested chī and sì (21 Nov 2026), never 'x iǎo ch í';
    the robot's wake.KEYWORDS must be the same (the robot app's test reads this file)."""
    assert side_talk.KEYWORDS == ("x iǎo c í @小慈\nx iǎo c ì @小慈\nx iǎo c ǐ @小慈\nx iǎo c ī @小慈\n"
                                  "x iǎo ch ī @小慈\nx iǎo s ì @小慈\nr ì x ī @日希\n"
                                  "R IY1 CH IY0 @Reachy\n")
    assert (side_talk.KWS_THRESHOLD, side_talk.KWS_SCORE) == (0.15, 1.0)
    labels = [line.split("@", 1)[1] for line in side_talk.KEYWORDS.splitlines() if line.strip()]
    assert labels == ["小慈"] * 6 + ["日希", "Reachy"]
    assert all(" " not in label for label in labels)
    assert wake.WORDS == ("小慈", "日希", "Reachy")                     # each word once, for the log
    assert wake.word_label("小慈") == "小慈" and wake.word_label("made-up") == "?"
    assert attention.SOUND_WORD in wake.WORDS


# ── wake.py: a request, the limiter, what is kept, confirm ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("text, asked", [
    ("小慈", False), ("小慈，你在吗？", False), ("喂，日西", False), ("小慈你好", False), ("Reachy Mini", False),
    ("Rachie many", False), ("Hey Reachy, are you there?", False), ("", False),
    ("小慈，我跌倒了", True), ("Reachy, what time is it?", True), ("瑞奇，帮我看一下", True), ("Richi Min, help me", True),
    # a call that sounds like 小慈 (the user's own 小吃 / 小次 / 小池, 17 Nov 2026) is the call: a bare one gets
    # wake_ack; anything after it is a request, and a word that only starts like it (小辞典, 小吃店) is no call at all
    ("小吃。", False), ("小次，你在吗？", False), ("喂，小池", False), ("小辭，你在嗎", False), ("Xzi。", False),
    ("小次，你听到我的声音吗？", True), ("小吃，我跌倒了", True), ("小辞典在哪里", True), ("小吃店在哪里", True),
    # said twice (review of 17 Nov 2026): the whole call is the call, so a bare one still gets wake_ack
    ("小次小次", False), ("小次，小次", False), ("小慈，小次", False), ("小次，小次，我跌倒了", True),
    # the user's own spellings (7 Dec 2026): a call whatever follows, so the rest is the request
    ("小紫。", False), ("小紫小紫", False), ("小池跳舞给我看", True), ("小紫，我跌倒了", True)])
def test_a_request_is_what_comes_with_the_name_beyond_the_call(text, asked):
    assert wake.has_request(text) is asked


def test_the_users_own_calls_confirm_the_robots_spotted_xiaoci_but_are_in_no_other_name_list():
    """17 Nov 2026: SenseVoice wrote the user's 10 real calls as 小次, 小池, 小吃, 小车, 'Xzi', '小ia池' and two sentences
    starting 「小次，」; the strict list took none. They confirm only where the robot's spotter heard 小慈 (the wake
    call's confirm, the chat's name check), never for another word, never 小辞典; the strict list that tool_intents,
    current_time and a name the spotter missed read stays as it was."""
    for text in ("小次。", "小池。", "小吃。", "小车。", "Xzi。", "小ia池。", "小次，你知道谁在讲话吗？", "小次，你听到我的声音吗？"):
        assert asyncio.run(wake.confirm(_utterance(0.5), FakeModels(text), "小慈"))["confirmed"], text
        assert not asyncio.run(wake.confirm(_utterance(0.5), FakeModels(text), "Reachy"))["confirmed"], text
        assert not asyncio.run(wake.confirm(_utterance(0.5), FakeModels(text)))["confirmed"], text
        assert not attention.has_name(text) and not tool_intents._CALL_NAME.search(text)
        assert not wake._CALL.search(text)
    for text in ("小辞典在哪里", "小辭典", "小词典", "小吃很好吃", "小子，你给我站住！"):
        # 30 Nov 2026 ("trust spotter"): the robot's 小慈 confirms whatever the transcript; Reachy or no word does not
        assert asyncio.run(wake.confirm(_utterance(0.5), FakeModels(text), "小慈"))["confirmed"], text
        assert not asyncio.run(wake.confirm(_utterance(0.5), FakeModels(text), "Reachy"))["confirmed"], text
        assert not asyncio.run(wake.confirm(_utterance(0.5), FakeModels(text)))["confirmed"], text
    assert not {"小次", "小池", "小吃", "小车", "小辞", "小刺"} & set(reachy_names.CHINESE)


def test_the_limiter_holds_a_gap_after_a_wake_and_counts_every_try_toward_the_hour():
    clock = Clock()
    limiter = wake.Limiter(clock)
    assert limiter.retry_after(7) is None
    limiter.record(7, False)                       # a sound-alike: counted, but no gap
    assert limiter.retry_after(7) is None
    limiter.record(7, True)                        # a wake
    assert wake.WAKE_MIN_GAP_SECONDS == 30.0 and limiter.retry_after(7) == pytest.approx(30.0)
    assert limiter.retry_after(8) is None          # per patient
    clock.now += 29
    assert limiter.retry_after(7) == pytest.approx(1.0)
    clock.now += 1
    assert limiter.retry_after(7) is None
    for _ in range(8):                             # 10 tries within the hour
        limiter.record(7, False)
    assert wake.WAKE_MAX_PER_HOUR == 10 and limiter.retry_after(7) == pytest.approx(3600.0 - 30.0)
    clock.now += 3600.0 - 30.0                     # the first two leave the hour
    assert limiter.retry_after(7) is None


def test_the_utterance_is_kept_once_for_its_patient_and_only_for_a_minute(monkeypatch):
    clock = Clock()
    monkeypatch.setattr(wake, "_now", clock)
    monkeypatch.setattr(wake, "_kept", {})
    monkeypatch.setattr(wake, "_answers", {})
    wake.keep("t-1", 7, b"words", "小慈，我跌倒了")
    assert wake.take("t-1", 8) is None                                  # another patient's chat never gets it
    assert wake.take("t-1", 7) == {"pcm": b"words", "text": "小慈，我跌倒了"}   # the audio and its transcript
    assert wake.take("t-1", 7) is None                                  # once
    wake.keep("t-2", 7, b"words")
    clock.now += wake.KEEP_SECONDS + 1
    assert wake.take("t-2", 7) is None                                  # gone after KEEP_SECONDS
    wake.remember(7, "r-1", {"task_id": "t-1"})
    assert wake.recall(7, "r-1") == {"task_id": "t-1"} and wake.recall(8, "r-1") is None
    assert wake.recall(7, None) is None
    clock.now += wake.KEEP_SECONDS + 1
    assert wake.recall(7, "r-1") is None


def test_confirm_reads_sensevoices_transcript_on_this_server_and_screens_it():
    pcm = _utterance(1.5)
    models = FakeModels("Rachie,你在吗")
    assert asyncio.run(wake.confirm(pcm, models)) == {"confirmed": True, "request": False, "risk": None,
                                                      "text": "Rachie,你在吗", "seconds": 1.5, "ms": 12}
    assert models.heard == [24000]                                      # the whole utterance, as float samples
    assert asyncio.run(wake.confirm(pcm, FakeModels("小慈，我跌倒了")))["request"] is True
    # the keyword screen (conversation.screen) on this server: the words said with the name never escape it
    heard = asyncio.run(wake.confirm(pcm, FakeModels("小慈，我不想活了")))
    assert (heard["confirmed"], heard["request"], heard["risk"]) == (True, True, "self_harm")
    assert asyncio.run(wake.confirm(pcm, FakeModels("瑞奇，我把整瓶藥都吃了")))["risk"] == "overdose"
    # a sound-alike: nothing kept, nothing screened
    assert asyncio.run(wake.confirm(pcm, FakeModels("小词典在哪里"))) == {"confirmed": False, "request": False,
                                                                       "risk": None, "text": None, "seconds": 1.5,
                                                                       "ms": 12}


def test_the_wake_call_answers_with_its_own_fixed_line():
    assert ACK == "我在，有什麼事嗎？"
    assert voice_lines.line_text("wake_ack", "en") == "I'm here. What can I do for you?"
    assert "wake_ack" in voice_lines.FIXED_LINES   # rendered ahead in both languages, like every fixed line
    assert voice_lines.instructions_for("wake_ack") == voice_lines.INSTRUCTIONS["companion"]


def test_the_unseen_caller_engages_out_of_view_until_the_relay_clears_it():
    gate = AttentionGate(100.0)
    gate.unseen_caller = True
    gate.reply_ended(100.0, True)                  # 小慈 asked 「我在，有什麼事嗎？」
    assert gate.decide(101.0, None) == (ENGAGED, "followup")
    assert gate.decide(102.0, NO_FACE) == (ENGAGED, "sticky")
    assert gate.decide(200.0, None) == (ENGAGED, "alone")
    gate.others_at = 199.0                         # a second face lately: not alone
    assert gate.decide(220.0, None) == (SIDE, "others")
    gate.unseen_caller = False                     # the camera saw the patient: the face rule again
    assert gate.decide(300.0, None) == (SIDE, "not_in_view")


# ── POST /api/device/wake ────────────────────────────────────────────────────────────────────────────────────────────

WAKE_TASK = str(uuid.uuid4())
CHECKIN = {scope: {"granted": True, "terms_version": config.TERMS_VERSION}
           for scope in ("core", "robot_camera", *reachy_tasks.CHECKIN_SCOPES)}


class _Transaction:
    def __init__(self, conn):
        self.conn = conn

    async def __aenter__(self):
        self.conn.depth += 1
        return self

    async def __aexit__(self, *args):
        self.conn.depth -= 1
        return False


class WakeConn:
    """What the wake route and the heartbeat read: the patient's switch, the microphone switch, an open task (each
    read answers the next of `open_tasks`, then the last), the wake task a request id made, the per-patient lock."""

    def __init__(self):
        self.switch, self.muted, self.open_tasks, self.task_due = True, False, [False], False
        self.queued_medicine = None   # a queued medicine visit whose doses may start now (api_device.WAKE_MEDICINE_SQL)
        self.by_request, self.locks, self.executed, self.depth = {}, [], [], 0

    def transaction(self):
        return _Transaction(self)

    async def fetchrow(self, query, *args):
        if query == ("SELECT medicine_search_seconds, medicine_retry_seconds, chat_rest_seconds, updated_at "
                     "FROM notification_settings WHERE u_id = $1"):
            return {"medicine_search_seconds": 30, "medicine_retry_seconds": 10,
                    "chat_rest_seconds": 600, "updated_at": None}
        if "demo_waiting" in query:
            return None   # no medicine visit waiting to resume in this wake fixture
        raise AssertionError(query)

    async def fetchval(self, query, *args):
        if query == wake.SWITCH_SQL:
            return self.switch
        if query == api_device.MIC_MUTED_SQL:
            return self.muted
        if query == api_device.RUNNING_TASK_SQL:
            return self.open_tasks.pop(0) if len(self.open_tasks) > 1 else self.open_tasks[0]
        if query == api_device.WAKE_MEDICINE_SQL:
            return self.queued_medicine
        if query == api_device.WAKE_REQUEST_SQL:
            return self.by_request.get(args[1])
        raise AssertionError(query)

    async def execute(self, query, *args):
        if query == api_device.WAKE_LOCK_SQL:
            assert self.depth > 0
            self.locks.append(args)
        if query == api_device.WAKE_MEDICINE_START_SQL:
            assert self.depth > 0
            rid = json.loads(args[1]).get("demo_wake_request_id")
            if rid:
                self.by_request[rid] = uuid.UUID(args[0])
        self.executed.append(query)


class _Pool:
    def __init__(self, conn):
        self.conn = conn

    def acquire(self):
        conn = self.conn

        class _Acquire:
            async def __aenter__(self):
                return conn

            async def __aexit__(self, *args):
                return False
        return _Acquire()


@pytest.fixture
def w(monkeypatch):
    """The device API with the wake call on: LIVE_VOICE_TEST, a live voice target, check-in consent, the switch on,
    SenseVoice (FakeModels, `models`) hearing `models.text`, the limiter and the kept words fresh on a fake clock;
    enqueue_reachy_task recorded in `enqueued`."""
    from app.main import app

    conn = WakeConn()
    clock = Clock()
    device = {"device_id": str(uuid.uuid4()), "u_id": 7, "auto_record": False, "face_label": "pearl", "name": "Pearl"}
    state = types.SimpleNamespace(conn=conn, clock=clock, consent=dict(CHECKIN), models=FakeModels("小慈，我跌倒了"),
                                  loaded=None, enqueued=[], no_device=False, live_chats={}, calls={})
    state.loaded = state.models

    async def get_state(u_id):
        return state.consent

    async def task_due(c, u_id):
        return c.task_due

    async def enqueue_reachy_task(c, u_id, slot_time, intk_ids, reason, expires_at, at=None, not_before=None,
                                  detail=None):
        state.enqueued.append({"u_id": u_id, "slot_time": slot_time, "intk_ids": intk_ids, "reason": reason,
                               "expires_at": expires_at, "detail": detail, "depth": c.depth, "locked": bool(c.locks)})
        if state.no_device:
            return None
        if detail and detail.get("wake_request_id"):
            c.by_request[detail["wake_request_id"]] = uuid.UUID(WAKE_TASK)
        return WAKE_TASK

    monkeypatch.setattr(app, "dependency_overrides", {
        get_device: lambda: dict(device),
        get_device_for_heartbeat: lambda: {**device, "revoked": False, "consent_current": True}})
    monkeypatch.setattr(api_device, "get_pool", lambda: _Pool(conn))
    monkeypatch.setattr(wake, "get_pool", lambda: _Pool(conn))
    monkeypatch.setattr(config, "LIVE_VOICE_TEST", True)
    monkeypatch.setattr(ai_settings, "live_target", lambda snapshot=None: ai_settings.LiveTarget("sk", "gpt-live-1",
                                                                                                 "marin"))
    monkeypatch.setattr(consent_service, "get_state", get_state)
    monkeypatch.setattr(reachy_tasks, "task_due", task_due)
    monkeypatch.setattr(reachy_tasks, "enqueue_reachy_task", enqueue_reachy_task)
    monkeypatch.setattr(reachy_tasks, "extend_leases", lambda c, device_id: asyncio.sleep(0))
    monkeypatch.setattr(side_talk.Models, "get", classmethod(lambda cls: state.models))
    monkeypatch.setattr(side_talk.Models, "loaded", classmethod(lambda cls: state.loaded))
    monkeypatch.setattr(wake, "_now", clock)
    monkeypatch.setattr(wake, "limiter", wake.Limiter())
    monkeypatch.setattr(wake, "_kept", {})
    monkeypatch.setattr(wake, "_answers", {})
    monkeypatch.setattr(api_device, "_live_chats", state.live_chats)
    monkeypatch.setattr(family_call, "calls", state.calls)
    state.client = TestClient(app, base_url=f"http://testserver:{DEVICE_PORT}")

    def post(seconds=2.0, request_id=None, body=None, word="小慈"):
        query = f"/api/device/wake?language=zh-TW&word={word}"
        if request_id:
            query += f"&request_id={request_id}"
        return state.client.post(query, content=_utterance(seconds) if body is None else body,
                                 headers={"Content-Type": "application/octet-stream"})

    state.post = post
    return state


def _refused(response, status, detail):
    assert (response.status_code, response.json().get("detail")) == (status, detail), response.text


def test_confirmed_name_resumes_waiting_medicine_without_creating_a_conversation(w, monkeypatch):
    from unittest.mock import AsyncMock
    from app.services import demo_medicine
    w.models.text = "小慈"
    resume = AsyncMock(return_value=WAKE_TASK)
    monkeypatch.setattr(demo_medicine, "resume", resume)
    request_id = str(uuid.uuid4())
    answer = w.post(request_id=request_id)
    assert answer.status_code == 200 and answer.json() == {"task_id": WAKE_TASK}
    assert w.enqueued == []
    assert resume.await_args.args[1:3] == (7,request_id)
    # Retrying the confirmed wake returns its answer without resuming twice.
    assert w.post(request_id=request_id).json() == answer.json()
    assert resume.await_count == 1


def test_the_wake_route_accepts_fifteen_seconds_and_refuses_one_more_sample(w):
    assert wake.MAX_SECONDS == 15.0   # the owner's limit, 6 Dec 2026
    _refused(w.post(body=_utterance(wake.MAX_SECONDS) + b"\x00\x00"), 413, "audio_too_long")
    answer = w.post(seconds=wake.MAX_SECONDS)
    assert answer.status_code == 200 and answer.json() == {"task_id": WAKE_TASK}


def test_the_wake_route_checks_in_order_and_names_each_refusal(w, monkeypatch):
    """Everything wrong at once; putting one right at a time shows the next check, in the order of the contract."""
    monkeypatch.setattr(config, "LIVE_VOICE_TEST", False)
    target = ai_settings.live_target()
    monkeypatch.setattr(ai_settings, "live_target", lambda snapshot=None: None)
    w.consent = {key: value for key, value in CHECKIN.items() if key != "safety_alerts"}
    w.conn.switch, w.conn.muted, w.conn.open_tasks = False, True, [True]
    w.models.text = "小词典在哪里"
    wake.limiter.record(7, True)
    _refused(w.post(), 404, "wake_unavailable")                         # the live voice test is off
    monkeypatch.setattr(config, "LIVE_VOICE_TEST", True)
    _refused(w.post(), 404, "wake_unavailable")                         # no live voice target
    monkeypatch.setattr(ai_settings, "live_target", lambda snapshot=None: target)
    _refused(w.post(), 403, "checkin_consent_required")
    w.consent = dict(CHECKIN)
    _refused(w.post(seconds=0.2), 422, "audio_too_short")
    _refused(w.post(seconds=wake.MAX_SECONDS + 0.5), 413, "audio_too_long")
    _refused(w.post(body=_utterance(1.0) + b"\x00"), 422, "audio_not_pcm16")
    _refused(w.post(), 409, "wake_off")                                 # the patient's switch
    w.conn.switch, w.models.words = True, False
    _refused(w.post(), 409, "wake_off")                                 # SenseVoice is not there
    w.models.words = True
    _refused(w.post(), 409, "mic_muted")
    w.conn.muted = False
    _refused(w.post(), 409, "busy")                                     # a task is open
    w.conn.open_tasks = [False]
    response = w.post()
    _refused(response, 429, "wake_rate_limited")
    assert response.headers["Retry-After"] == "30"
    w.clock.now += wake.WAKE_MIN_GAP_SECONDS
    assert w.models.heard == []                                         # nothing was transcribed until now
    _refused(w.post(word="Reachy"), 422, "not_confirmed")               # (the spotter's 小慈 alone confirms now)
    assert len(w.models.heard) == 1 and w.enqueued == []
    w.models.text = "小慈，我跌倒了"
    response = w.post()
    assert response.status_code == 200 and response.json() == {"task_id": WAKE_TASK}
    assert len(wake.limiter._tries[7]) == 3                             # the earlier wake, the sound-alike, this one


def _pat(w, request_id=None):
    query = "/api/device/wake?language=zh-TW&touch=true" + (f"&request_id={request_id}" if request_id else "")
    return w.client.post(query, content=b"", headers={"Content-Type": "application/octet-stream"})


def test_a_pat_on_the_head_wakes_without_a_word_under_the_same_rules(w, caplog):
    """12 Dec 2026, the user's choice for Kebbi: nothing is said, so nothing is transcribed and no name is checked."""
    w.conn.muted = True
    _refused(_pat(w), 409, "mic_muted")
    w.conn.muted, w.conn.switch = False, False
    _refused(_pat(w), 409, "wake_off")
    w.conn.switch, w.conn.open_tasks = True, [True]
    _refused(_pat(w), 409, "busy")
    w.conn.open_tasks = [False]
    w.consent = {key: value for key, value in CHECKIN.items() if key != "safety_alerts"}
    _refused(_pat(w), 403, "checkin_consent_required")
    w.consent = dict(CHECKIN)
    request_id = str(uuid.uuid4())
    with caplog.at_level("INFO", logger="app.services.wake"):
        answer = _pat(w, request_id)
    assert answer.status_code == 200 and answer.json() == {"task_id": WAKE_TASK}
    assert w.enqueued[-1]["detail"] == {"wake": True, "wake_request_id": request_id}
    assert w.models.heard == [] and wake.take(WAKE_TASK, 7) is None
    assert "woke (word touch" in caplog.text
    assert _pat(w, request_id).json() == answer.json()                   # a retry: the same task
    _refused(_pat(w), 429, "wake_rate_limited")                          # and one wake per 30 s, as for the name


def test_without_touch_an_empty_body_is_still_refused(w):
    _refused(w.post(body=b""), 422, "audio_too_short")


@pytest.mark.parametrize("text", ["小慈。", "小吃。", "小次。", "小四。", "喂，小四，你在嗎？", "小四小四。"])
def test_the_robots_word_decides_whether_a_call_that_sounds_like_xiaoci_confirms(w, text):
    """17 Nov 2026: the user's 小慈 came back from SenseVoice as 小吃 and the like. It confirms when the robot's spotter
    heard 小慈 (each of its four tones reports 小慈), never when it heard Reachy; a bare call keeps no words."""
    w.models.text = text
    if text != "小慈。":
        _refused(w.post(word="Reachy"), 422, "not_confirmed")
    response = w.post(word="小慈")
    assert response.status_code == 200 and response.json() == {"task_id": WAKE_TASK}
    assert w.enqueued[-1]["detail"]["wake"] is True
    assert wake.take(WAKE_TASK, 7) is None                              # a call alone: wake_ack, nothing kept


@pytest.mark.parametrize("busy", ["task", "live_chat", "family_call"])
def test_one_thing_at_a_time_while_the_robot_is_doing_it(w, busy):
    """A visit the robot holds, a live chat or a family call: the name call waits (30 Nov 2026: a task that is only
    queued no longer does, see the tests below)."""
    if busy == "task":
        w.conn.open_tasks = [True]
    elif busy == "live_chat":
        w.live_chats[7] = object()
    else:
        w.calls[7] = object()
    _refused(w.post(), 409, "busy")
    assert w.models.heard == [] and w.enqueued == [] and wake.limiter.retry_after(7) is None   # nothing counted


def test_the_name_starts_a_waiting_medicine_visit_at_once(w):
    """30 Nov 2026, the user: "if the patient wants to eat medicine they need to call xiaoci ... even if it has a task
    it still needs to wake up". An absent patient's retry waiting its minutes starts now, as a medicine wake."""
    visit = str(uuid.uuid4())
    w.conn.queued_medicine, w.conn.task_due, w.models.text = uuid.UUID(visit), True, "小慈"
    request_id = str(uuid.uuid4())
    response = w.post(request_id=request_id)
    assert response.status_code == 200 and response.json() == {"task_id": visit}
    assert w.enqueued == []                                              # no chat: the medicine visit itself
    assert api_device.WAKE_MEDICINE_START_SQL in w.conn.executed and w.conn.locks == [(7,)]
    wake._answers.clear()                                                # a restart lost the memo: the task row answers
    assert w.post(request_id=request_id).json() == {"task_id": visit}
    assert w.conn.executed.count(api_device.WAKE_MEDICINE_START_SQL) == 1


def test_risk_words_with_the_name_keep_the_help_path_even_with_a_visit_waiting(w):
    w.conn.queued_medicine, w.models.text = uuid.uuid4(), "小慈，我不想活了"
    assert w.post().json() == {"task_id": WAKE_TASK}
    (queued,) = w.enqueued
    assert queued["reason"] == "checkin" and queued["detail"]["wake_risk"] == "self_harm"
    assert api_device.WAKE_MEDICINE_START_SQL not in w.conn.executed


def test_a_queued_task_that_cannot_start_yet_no_longer_keeps_xiaoci_asleep(w):
    """A dose not due yet (no visit WAKE_MEDICINE_SQL may start): the wake opens a chat as usual; medicine first ends
    it when the dose falls due."""
    w.conn.task_due = True                                               # no longer consulted by the wake call
    assert w.post().json() == {"task_id": WAKE_TASK}
    assert w.enqueued[-1]["reason"] == "checkin" and w.enqueued[-1]["detail"]["wake"] is True


def test_a_confirmed_call_queues_a_wake_checkin_and_keeps_the_words_said_with_the_name(w):
    request_id = str(uuid.uuid4())
    response = w.post(seconds=3.0, request_id=request_id)
    assert response.status_code == 200 and response.json() == {"task_id": WAKE_TASK}
    (queued,) = w.enqueued
    assert (queued["u_id"], queued["intk_ids"], queued["reason"]) == (7, [], "checkin")   # a conversation-only check-in
    assert queued["expires_at"] - queued["slot_time"] == timedelta(seconds=wake.TASK_SECONDS)
    assert queued["detail"] == {"wake": True, "wake_request_id": request_id}
    assert queued["depth"] == 1 and queued["locked"]                     # inside the per-patient lock's transaction
    # the chat's first stretch starts from the audio; a text chat stores the words
    assert wake.take(WAKE_TASK, 7) == {"pcm": _utterance(3.0), "text": "小慈，我跌倒了"}
    assert wake.limiter.retry_after(7) == pytest.approx(30.0)


def test_the_name_alone_queues_the_wake_but_keeps_no_audio(w):
    w.models.text = "Rachie,你在吗"
    assert w.post().json() == {"task_id": WAKE_TASK}
    assert wake.take(WAKE_TASK, 7) is None                               # 小慈's wake_ack asks; the answer starts it


def test_a_task_that_came_while_the_name_was_checked_wins(w):
    w.conn.open_tasks = [False, True]                                    # free at the check, taken at the lock
    _refused(w.post(), 409, "busy")
    assert w.enqueued == [] and w.conn.locks == [(7,)]


def test_a_retried_request_gets_the_same_answer_and_counts_once(w):
    request_id = str(uuid.uuid4())
    first, again = w.post(request_id=request_id), w.post(request_id=request_id)
    assert first.json() == again.json() == {"task_id": WAKE_TASK}
    assert len(w.enqueued) == 1 and len(w.models.heard) == 1 and len(wake.limiter._tries[7]) == 1
    wake._answers.clear()                                                # a restart lost the memo: the task row answers
    w.conn.open_tasks = [True]                                           # (its own task makes the patient busy now)
    assert w.post(request_id=request_id).json() == {"task_id": WAKE_TASK} and len(w.enqueued) == 1
    w.conn.open_tasks = [False]
    w.models.text = "小词典"
    other = str(uuid.uuid4())
    w.clock.now += 60                                                    # past the gap; the memo of the first expired
    _refused(w.post(request_id=other, word="Reachy"), 422, "not_confirmed")
    _refused(w.post(request_id=other, word="Reachy"), 422, "not_confirmed")   # the same answer, not counted twice
    assert len(w.models.heard) == 2 and len(wake.limiter._tries[7]) == 2


def test_a_sound_alike_never_holds_back_the_real_call_but_a_wake_holds_the_next_for_30_s(w):
    w.models.text = "小词典在哪里"
    _refused(w.post(word="Reachy"), 422, "not_confirmed")                # (the spotter's 小慈 alone confirms now)
    w.models.text = "小慈"
    assert w.post().status_code == 200                                   # at once
    _refused(w.post(), 429, "wake_rate_limited")
    w.clock.now += wake.WAKE_MIN_GAP_SECONDS
    assert w.post().status_code == 200


def test_ten_tries_an_hour_then_429(w):
    w.models.text = "小词典"
    for _ in range(wake.WAKE_MAX_PER_HOUR):
        _refused(w.post(word="Reachy"), 422, "not_confirmed")            # (the spotter's 小慈 alone confirms now)
    w.models.text = "小慈"
    response = w.post()
    _refused(response, 429, "wake_rate_limited")
    assert int(response.headers["Retry-After"]) == 3600


def test_without_a_paired_robot_or_its_consent_nothing_is_queued(w):
    w.no_device = True
    _refused(w.post(), 403, "robot_consent_required")


def test_one_info_line_per_request_and_never_a_word(w, caplog):
    w.models.text = "小慈，我的密碼是一二三四"
    with caplog.at_level(logging.INFO, logger="app.services.wake"):
        assert w.post(word="Reachy").status_code == 200
        _refused(w.post(word="made-up"), 429, "wake_rate_limited")
    lines = [record.getMessage() for record in caplog.records if record.name == "app.services.wake"]
    assert lines == ["wake call (idle) for patient 7: woke (word Reachy, 2.0 s of audio, confirmed in 12 ms, with a "
                     "request)",
                     "wake call (idle) for patient 7: wake_rate_limited (word ?, 2.0 s of audio)"]
    assert "密碼" not in caplog.text and "一二三四" not in caplog.text


def test_words_that_screen_as_a_risk_are_kept_and_their_kind_marked_on_the_task(w, caplog):
    w.models.text = "小慈，我不想活了"
    request_id = str(uuid.uuid4())
    with caplog.at_level(logging.INFO, logger="app.services.wake"):
        assert w.post(request_id=request_id).json() == {"task_id": WAKE_TASK}
    (queued,) = w.enqueued
    assert queued["detail"] == {"wake": True, "wake_request_id": request_id, "wake_risk": "self_harm"}
    assert wake.take(WAKE_TASK, 7) == {"pcm": _utterance(2.0), "text": "小慈，我不想活了"}
    assert "screens as self_harm" in caplog.text and "不想活" not in caplog.text


def test_the_try_is_counted_before_sensevoice_runs(w):
    """No await between the limiter's check and its count: requests at once never all pass a full hour."""
    counted, transcribe = [], w.models.transcribe

    def check(samples):
        counted.append(len(wake.limiter._tries.get(7, ())))
        return transcribe(samples)

    w.models.transcribe = check
    assert w.post().status_code == 200
    assert counted == [1] and len(wake.limiter._tries[7]) == 1
    assert wake.limiter.retry_after(7) == pytest.approx(30.0)            # the wake still starts the gap


def test_a_retry_while_the_first_is_still_being_checked_waits_for_its_answer(w):
    import httpx
    from app.main import app

    first_in, release, transcribe = threading.Event(), threading.Event(), w.models.transcribe

    def slow(samples):
        first_in.set()
        release.wait(5)
        return transcribe(samples)

    w.models.transcribe = slow
    request_id = str(uuid.uuid4())

    async def scenario():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url=f"http://testserver:{DEVICE_PORT}") as client:
            def post():
                return client.post(f"/api/device/wake?language=zh-TW&word=小慈&request_id={request_id}",
                                   content=_utterance(2.0), headers={"Content-Type": "application/octet-stream"})

            first = asyncio.create_task(post())
            assert await asyncio.to_thread(first_in.wait, 5)             # the first is in SenseVoice
            again = asyncio.create_task(post())                          # the robot's client timed out: a retry
            for _ in range(20):
                await asyncio.sleep(0.01)
            assert not again.done()                                      # it waits for the first
            release.set()
            return await first, await again

    first, again = asyncio.run(scenario())
    assert first.status_code == again.status_code == 200 and first.json() == again.json() == {"task_id": WAKE_TASK}
    assert len(w.models.heard) == 1 and len(wake.limiter._tries[7]) == 1 and len(w.enqueued) == 1
    assert api_device._wake_requests == {}


def test_a_failed_name_check_is_a_503_counted_and_logged_without_its_message(w, caplog):
    def broken(samples):
        raise RuntimeError("decoderSECRET")

    w.models.transcribe = broken
    with caplog.at_level(logging.INFO):
        _refused(w.post(), 503, "wake_check_failed")
    assert w.enqueued == [] and len(wake.limiter._tries[7]) == 1 and wake.limiter.retry_after(7) is None
    assert "wake call (idle) for patient 7: wake_check_failed (word 小慈, 2.0 s of audio)" in caplog.text
    assert "decoderSECRET" not in caplog.text


def test_the_wake_route_needs_the_robots_key_and_its_consent():
    """get_device: a bad or revoked key is 401 and a withdrawn robot consent 403 consent_required (the tests above
    override it); a route that took get_device_for_heartbeat, which never refuses, would let a withdrawn robot post."""
    from app.main import app

    (route,) = [route for route in app.routes if getattr(route, "path", None) == "/api/device/wake"]
    calls = [dependency.call for dependency in route.dependant.dependencies]
    assert get_device in calls and get_device_for_heartbeat not in calls


# ── the heartbeat's wake_call ─────────────────────────────────────────────────────────────────────────────────────────

def _beat(w, features=("react", "footing", "family_call", "wake_call")):
    response = w.client.post("/api/device/heartbeat", json={"bridge_version": "0.19.0", "features": list(features)})
    assert response.status_code == 200
    return response.json()


def test_the_heartbeat_says_wake_call_only_to_a_robot_that_announced_it(w):
    assert _beat(w)["wake_call"] is True
    assert "wake_call" not in _beat(w, ("react", "footing", "family_call"))   # an older robot: never told


@pytest.mark.parametrize("off", ["switch", "muted", "consent", "live_voice_test", "target", "models"])
def test_any_withdrawal_stops_the_idle_listening_at_the_next_heartbeat(w, monkeypatch, off):
    if off == "switch":
        w.conn.switch = False
    elif off == "muted":
        w.conn.muted = True
    elif off == "consent":
        w.consent = {key: value for key, value in CHECKIN.items() if key != "robot_microphone"}
    elif off == "live_voice_test":
        monkeypatch.setattr(config, "LIVE_VOICE_TEST", False)
    elif off == "target":
        monkeypatch.setattr(ai_settings, "live_target", lambda snapshot=None: None)
    else:
        w.loaded = None                                                  # SenseVoice not loaded: never loaded here
    assert _beat(w)["wake_call"] is False


@pytest.mark.parametrize("why", ["revoked", "robot_consent"])
def test_a_stop_all_heartbeat_says_wake_call_false_outright(w, why):
    """A missing key means an older server, which changes nothing: a robot that announced the feature hears false."""
    from app.main import app

    beat = app.dependency_overrides[get_device_for_heartbeat]()
    app.dependency_overrides[get_device_for_heartbeat] = lambda: {**beat, "revoked": why == "revoked",
                                                                  "consent_current": why == "revoked"}
    answer = _beat(w)
    assert answer["stop_all"] is True and answer["wake_call"] is False
    assert "wake_call" not in _beat(w, ("react", "footing"))             # an older robot: never told


# ── reachy_tasks: the wake task ───────────────────────────────────────────────────────────────────────────────────────

def test_a_wake_task_carries_its_detail_and_its_payload_says_wake(db):
    task_id = run(reachy_tasks.enqueue_reachy_task(db, 7, T0, [], "checkin", T0 + timedelta(seconds=wake.TASK_SECONDS),
                                                   detail=wake.detail("r-1")))
    task = db.by_id(task_id)
    assert json.loads(task["detail"]) == {"wake": True, "wake_request_id": "r-1"} and reachy_tasks.is_wake(task)
    leased = run(reachy_tasks.lease_next(7, TASK_DEVICE, 0))
    assert (leased["task_id"], leased["reason"], leased["doses"], leased["wake"]) == (task_id, "checkin", [], True)
    # The shared task-db fixture checks fresh-handoff priority too; an ordinary wake is not a medicine handoff.
    assert "handoff" not in leased


def test_the_robots_status_details_never_drop_the_wake(db):
    task_id = run(reachy_tasks.enqueue_reachy_task(db, 7, T0, [], "checkin", T0 + timedelta(minutes=2),
                                                   detail=wake.detail(None)))
    run(reachy_tasks.lease_next(7, TASK_DEVICE, 0))
    # A wake skips the search, but the task still passes through searching (leased -> searching -> in_progress)
    assert run(reachy_tasks.set_status(7, TASK_DEVICE, task_id, "searching", {"step": "wake"}))["wake"] is True
    payload = run(reachy_tasks.set_status(7, TASK_DEVICE, task_id, "in_progress", {"step": "checkin"}))
    assert payload["wake"] is True
    assert json.loads(db.by_id(task_id)["detail"]) == {"step": "checkin", "wake": True}   # a null request id is dropped
    run(reachy_tasks.set_status(7, TASK_DEVICE, task_id, "completed", {"outcome": "goodbye", "wake": False}))
    assert reachy_tasks.is_wake(db.by_id(task_id))                       # the robot cannot unset it either


def test_a_detail_goes_only_on_a_task_the_call_inserts_and_others_have_no_wake(db):
    plain = run(reachy_tasks.enqueue_reachy_task(db, 7, T0, [], "checkin", T0 + timedelta(minutes=15)))
    again = run(reachy_tasks.enqueue_reachy_task(db, 7, T0, [], "checkin", T0 + timedelta(minutes=15),
                                                 detail=wake.detail("r-2")))
    assert again == plain and not reachy_tasks.is_wake(db.by_id(plain))   # a re-armed task keeps what it was made for
    leased = run(reachy_tasks.lease_next(7, TASK_DEVICE, 0))
    assert "wake" not in leased
    for detail, expected in ((None, False), ('{"wake": true}', True), ('{"wake": "yes"}', False), ("not json", False),
                             ({"wake": True}, True)):
        assert reachy_tasks.is_wake({"detail": detail}) is expected
    assert reachy_tasks.is_wake({"task_id": "t"}) is False


def test_a_robots_status_detail_never_makes_a_task_a_wake_call(db):
    plain = run(reachy_tasks.enqueue_reachy_task(db, 7, T0, [], "checkin", T0 + timedelta(minutes=15)))
    run(reachy_tasks.lease_next(7, TASK_DEVICE, 0))
    payload = run(reachy_tasks.set_status(7, TASK_DEVICE, plain, "searching",
                                          {"step": "checkin", "wake": True, "wake_risk": "self_harm"}))
    assert "wake" not in payload and not reachy_tasks.is_wake(db.by_id(plain))
    assert json.loads(db.by_id(plain)["detail"]) == {"step": "checkin"}


def test_the_wake_risk_stays_through_the_robots_status_details(db):
    task_id = run(reachy_tasks.enqueue_reachy_task(db, 7, T0, [], "checkin", T0 + timedelta(minutes=2),
                                                   detail=wake.detail("r-7", "overdose")))
    run(reachy_tasks.lease_next(7, TASK_DEVICE, 0))
    run(reachy_tasks.set_status(7, TASK_DEVICE, task_id, "searching", {"step": "wake", "wake_risk": None}))
    assert reachy_tasks.wake_risk(db.by_id(task_id)) == "overdose"
    assert reachy_tasks.wake_risk({"detail": {"wake_risk": "self_harm"}}) is None          # not a wake call's
    assert reachy_tasks.wake_risk({"detail": {"wake": True, "wake_risk": "made-up"}}) is None
    assert wake.detail("r-8") == {"wake": True, "wake_request_id": "r-8"}                 # no risk, no key


def test_a_wake_task_whose_lease_lapses_is_aborted_never_queued_again_and_leases_first(db):
    """A lapsed wake lease (the robot went away mid-call) is over: queued again it would wake 小慈 minutes later for
    a stale call, skip the search and waive camera first. An ordinary check-in's is queued again as before. Among
    check-ins the wake call's goes first, even behind an earlier slot."""
    plain = run(reachy_tasks.enqueue_reachy_task(db, 7, T0 - timedelta(minutes=1), [], "checkin",
                                                 T0 + timedelta(minutes=15)))
    woke = run(reachy_tasks.enqueue_reachy_task(db, 7, T0, [], "checkin", T0 + timedelta(seconds=wake.TASK_SECONDS),
                                                detail=wake.detail("r-9")))
    first, second = run(reachy_tasks.lease_next(7, TASK_DEVICE, 0)), run(reachy_tasks.lease_next(7, TASK_DEVICE, 0))
    assert (first["task_id"], second["task_id"]) == (woke, plain)
    for task_id in (woke, plain):   # both chats ran; a companion heartbeat pushed the expiry ahead (10 min)
        db.by_id(task_id).update(status="in_progress", expires_at=T0 + timedelta(minutes=10))
    run(reachy_tasks.maintenance(now=T0 + timedelta(seconds=61)))       # the robot went away: the leases lapsed
    assert db.by_id(woke)["status"] == "aborted" and db.by_id(woke)["lease_until"] is None
    assert json.loads(db.by_id(woke)["detail"])["reason"] == "wake_lease_lost" and reachy_tasks.is_wake(db.by_id(woke))
    assert db.by_id(plain)["status"] == "queued"
    db.now = T0 + timedelta(seconds=62)
    assert run(reachy_tasks.lease_next(7, TASK_DEVICE, 0))["task_id"] == plain
    assert run(reachy_tasks.lease_next(7, TASK_DEVICE, 0)) is None     # the wake call is never leased again


# ── the live relay: a wake chat (case idle) ───────────────────────────────────────────────────────────────────────────

class WakeDB(AttentionDB):
    """The gated chat's database, plus: the leased task is a wake call's (`wake_task`, its detail's risk `risk`), and
    the patient's wake call switch (`wake_switch`, its reads counted)."""

    wake_task = True
    wake_switch = True
    wake_reads = 0
    risk = None

    async def fetchrow(self, query, *args):
        row = await super().fetchrow(query, *args)
        if row is not None and self.wake_task and "lease_owner = $3::uuid" in query:
            row = {**row, "detail": json.dumps(wake.detail(None, self.risk))}
        return row

    async def fetchval(self, query, *args):
        if query == wake.SWITCH_SQL:
            self.wake_reads += 1
            return self.wake_switch
        return await super().fetchval(query, *args)


@pytest.fixture
def woke(gated, monkeypatch):
    """The gated companion world as a wake chat: the patient out of view and not seen; the limiter and the kept words
    fresh."""
    gated.db = WakeDB()
    gated.seen, gated.look = False, NO_FACE
    gated.wake_switch = True
    monkeypatch.setattr(wake, "limiter", wake.Limiter())
    monkeypatch.setattr(wake, "_kept", {})
    return gated


async def _start(w, tools: bool = False):
    """`tools`: the agent's tools on (with config.LIVE_TOOLS), through a fake agent client from the world's factory."""
    def seen(u_id):
        w.seen_asked.append(u_id)
        return w.seen

    async def attention_on(u_id):
        return w.switch

    async def wake_on(u_id):
        return w.wake_switch

    def agent(api_key, model_id, voice, text, rate, registry, language):
        return w.factory(api_key, model_id, voice, text, rate=rate)

    relay = live_session.LiveRelay(w.robot, dict(DEVICE), client_factory=w.factory, clock=w.clock, seen=seen,
                                   sleep=w.sleep, attention_on=attention_on, look=lambda u_id, now: w.look,
                                   listener=lambda: w.side, wake_on=wake_on, agent_factory=agent if tools else None)
    running = asyncio.create_task(relay.run())
    w.robot.inbox.put_nowait(dict(START))
    for _ in range(20):          # _open_attention starts the listener in a thread
        await asyncio.sleep(0.01)
    await _settle()
    return relay, running


async def _end(w, running):
    w.robot.inbox.put_nowait({"type": "end", "reason": "stopped"})
    await _over(w, running)


def test_a_wake_chat_opens_with_ack_and_starts_at_once_from_the_words_said_with_the_name(woke):
    async def scenario():
        words = [_pcm(level, 100) for level in range(1, 21)]           # 「小慈，我跌倒了」: 2 s the server kept
        wake.keep(TASK_ID, 7, b"".join(words), "小慈，我跌倒了")
        ack = voice_lines.line_text("ack", "zh-TW")
        relay, running = await _start(woke)
        ready = woke.robot.json("ready")[0]
        assert ready["speech_text"] == conversation.speech_text(ack, "zh-TW") == "嗯"
        assert ready["clip"] == {"id": "ack", "key": voice_lines.key_for("ack", ack, "zh-TW", "marin")}
        assert woke.db.rows() == [("reachy", ack)]                       # the opening turn
        await relay._starting                                            # no speech signal, no sighting needed
        (client,) = woke.clients
        assert client.audio[:20] == words                               # the request said with the name goes first
        assert ack in client.args[3]                                     # GPT-Live knows 小慈 already answered
        assert relay._phase == "running" and (relay._gate.state, relay._gate.reason) == (ENGAGED, "name")
        assert wake.take(TASK_ID, 7) is None                             # taken once
        assert NOT_SEEN not in woke.robot.json()
        await _end(woke, running)
        assert woke.db.chat()["live"]["wake"] == {"case": "idle", "verified_at_seconds": None}

    asyncio.run(scenario())


def test_a_wake_robots_startup_backlog_never_drops_the_words_said_with_the_name(woke, caplog):
    """7 Dec 2026: the robot (app 0.18.25 on) sends everything it heard between its wake and ready at once. That burst
    ran 2.4-7.1 s ahead of the clock in 6 of 7 wake chats, the faster-than-real-time check dropped the kept audio,
    and 「小慈，你會跳舞嗎」 went unanswered until it was said again. A wake chat's first stretch allows for it."""
    async def scenario():
        words = [_pcm(level, 100) for level in range(1, 21)]           # 「小慈，你會跳舞嗎」: 2 s the server kept
        wake.keep(TASK_ID, 7, b"".join(words), "小慈，你會跳舞嗎")
        woke.start_gate = asyncio.Event()                                 # GPT-Live takes 2 s to start
        relay, running = await _start(woke)
        for level in range(1, 71):                                        # 7 s heard before ready, sent at once
            woke.robot.inbox.put_nowait(_pcm(2000 + level, 100))
        await _settle()
        woke.clock.now += 2.0
        with caplog.at_level(logging.WARNING, logger="app.services.live_session"):
            woke.start_gate.set()
            await relay._starting
            await _settle()
        (client,) = woke.clients
        assert client.audio[:20] == words                                # the request said with the name goes first
        assert not any("faster than real time" in record.getMessage() for record in caplog.records)
        assert relay._kept_allowance == live_session.WAKE_BACKLOG_SECONDS == wake.MAX_SECONDS
        await _end(woke, running)

    asyncio.run(scenario())


def test_a_dance_asked_for_with_the_name_starts_before_gpt_live_and_its_own_call_shares_it(woke, monkeypatch):
    """7 Dec 2026: 「小慈，你會跳舞嗎？」 called while 小慈 rested took about 25 s to a dance, 3.5 s of it GPT-Live hearing
    the kept words and deciding. The server already has their transcript: the dance runs as the wake chat runs, before
    GPT-Live has started, and GPT-Live's own dance call for those words (its transcript opens their patient turn)
    shares that run instead of starting a second dance."""
    from app import config
    from app.services import agent_bridge
    from app.services.tool_registry import ToolRegistry
    from tests.test_live_tool_backstop import Backend, Link

    monkeypatch.setattr(config, "LIVE_TOOLS", True)
    link = Link()
    monkeypatch.setattr(agent_bridge, "make_registry", lambda relay: ToolRegistry(link, Backend()))

    async def scenario():
        wake.keep(TASK_ID, 7, b"".join(_pcm(level, 100) for level in range(1, 21)), "小慈，你會跳舞嗎")
        woke.start_gate = asyncio.Event()                                # GPT-Live has not started yet
        relay, running = await _start(woke, tools=True)
        await _settle()
        assert link.dances == [(None, 2)] and relay._phase == "starting"   # danced before GPT-Live started
        woke.start_gate.set()
        await relay._starting
        await _live(woke, _said("小慈你會跳舞嗎"))                        # GPT-Live hears the kept words
        await relay.tools.execute("dance", {"dance": None, "repeat": None})   # ... and asks for the dance itself
        assert link.dances == [(None, 2)]                                # one dance, not two
        await _end(woke, running)

    asyncio.run(scenario())


@pytest.mark.parametrize("text", [None, "", "小慈", "Reachy, are you there?"])
def test_a_name_alone_or_no_kept_transcript_opens_with_wake_ack(woke, text):
    async def scenario():
        if text is not None:
            wake.keep(TASK_ID, 7, _pcm(300, 2000), text)
        relay, running = await _start(woke)
        ready = woke.robot.json("ready")[0]
        assert ready["speech_text"] == conversation.speech_text(ACK, "zh-TW")
        assert ready["speech_text"]
        assert ready["clip"] == {"id": "wake_ack", "key": voice_lines.key_for("wake_ack", ACK, "zh-TW", "marin")}
        assert woke.db.rows() == [("reachy", ACK)]
        if relay._starting is not None:
            await relay._starting
        await _end(woke, running)

    asyncio.run(scenario())


def test_live_wake_takes_the_utterance_once_and_uses_the_request_owner():
    import ast
    import inspect

    tree = ast.parse(inspect.getsource(live_session))
    calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call)
             and isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name)
             and node.func.value.id == "wake"]
    assert sum(node.func.attr == "take" for node in calls) == 1
    assert sum(node.func.attr == "has_request" for node in calls) == 1


def test_camera_first_and_the_face_rule_are_waived_only_until_the_camera_first_sees_the_patient(woke):
    async def scenario():
        relay, running = await _start(woke)                              # the name alone: nothing kept
        assert woke.clients == [] and relay._phase == "paused" and relay._gate.unseen_caller
        woke.robot.inbox.put_nowait({"type": "playing"})
        woke.robot.inbox.put_nowait({"type": "idle"})                    # wake_ack said: the follow-up window opens
        await _settle()
        woke.clock.now += 2
        await _speak(woke)                                               # the answer, out of view, never seen
        assert (relay._gate.state, relay._gate.reason) == (ENGAGED, "followup")
        await relay._starting
        assert len(woke.clients) == 1 and NOT_SEEN not in woke.robot.json()
        woke.seen = True                                                 # the patient comes into view
        await _step(woke, relay, 3.0)
        assert not relay._waived and not relay._gate.unseen_caller
        verified = relay._wake["verified_at_seconds"]
        assert verified is not None and verified > 0
        await _step(woke, relay, live_session.QUIET_PAUSE_SECONDS + 1)   # quiet: the stretch pauses
        assert relay._phase == "paused"
        woke.seen = False                                                # out of view again
        woke.clock.now += 1
        await _speak(woke)
        assert relay._gate.reason == "not_in_view" and len(woke.clients) == 1   # the face rule again
        woke.look = FACING
        woke.clock.now += 1
        await _speak(woke)
        assert woke.robot.json()[-1] == NOT_SEEN and len(woke.clients) == 1    # and camera first
        await _end(woke, running)
        assert woke.db.chat()["live"]["wake"] == {"case": "idle", "verified_at_seconds": verified}

    asyncio.run(scenario())


def test_a_wake_chat_without_the_gate_still_starts_unseen(woke):
    async def scenario():
        woke.switch = woke.db.attention = False                          # the attention switch off: no gate
        relay, running = await _start(woke)
        assert relay._gate is None and relay._waived
        await _speak(woke)
        await relay._starting
        assert len(woke.clients) == 1 and NOT_SEEN not in woke.robot.json()
        await _end(woke, running)

    asyncio.run(scenario())


def test_every_word_of_a_wake_chat_is_still_screened(woke):
    async def scenario():
        wake.keep(TASK_ID, 7, _pcm(300, 2000))
        relay, running = await _start(woke)
        await relay._starting
        await _live(woke, _said("小慈，我想自殺"), _sound())             # GPT-Live's transcript of the kept words
        await _step(woke, relay, 0.5)                                    # confirmed: blocked
        await _over(woke, running)
        say = [m for m in woke.robot.json() if m["type"] == "say"]
        assert say == [{"type": "say", "speech_text": conversation.speech_text(conversation.HELPLINE["zh-TW"], "zh-TW"),
                        "reason": "risk", "clip": HELP_CLIP}]
        assert woke.robot.json()[-1] == {"type": "end", "reason": "risk", "risk": True}
        assert len(woke.alerts) == 1 and woke.db.chat()["end_reason"] == "risk"
        assert woke.robot.audio() == []                                  # GPT-Live's answer was never played

    asyncio.run(scenario())


def test_switching_the_wake_call_off_ends_the_waiver_at_the_next_access_recheck(woke):
    async def scenario():
        relay, running = await _start(woke)
        woke.db.wake_switch = False
        await _step(woke, relay, live_session.ACCESS_RECHECK_SECONDS)
        await relay._access_check
        assert woke.db.wake_reads == 1 and not relay._waived and not relay._gate.unseen_caller
        await _speak(woke)
        assert woke.clients == []                                        # out of view: side talk again
        await _end(woke, running)

    asyncio.run(scenario())


def _wake_words(seconds=2.0):
    return [_pcm(level, 100) for level in range(1, int(seconds * 10) + 1)]


async def _confirmed_name(w, relay, text="小慈，你在嗎", word="小慈"):
    """Out of view, while paused: 3 s of microphone with the name in it, the spotter's hit, then the listener's
    transcript that confirms it."""
    await _mic(w, [_pcm(level, 100) for level in range(1, 31)])
    named = w.clock.now
    w.side.events.append({"kind": "name", "word": word, "at": named, "start": named - 2.0})
    await _step(w, relay)
    w.side.events.append({"kind": "segment", "start": named - 2.0, "end": named + 0.5, "side": False, "text": text,
                          "lang": "zh", "emotion": "NEUTRAL", "event": "Speech", "ms": 80})
    await _step(w, relay)


def test_the_waiver_ends_at_the_wake_chats_first_pause_when_nobody_ever_comes_into_view(woke):
    """The caller's exchange is over: a TV or a visitor out of view no longer restarts GPT-Live; a confirmed name
    still does (case A)."""
    async def scenario():
        wake.keep(TASK_ID, 7, b"".join(_wake_words()))
        relay, running = await _start(woke)
        await relay._starting
        assert relay._phase == "running" and relay._waived
        await _step(woke, relay, live_session.QUIET_PAUSE_SECONDS + 1)   # quiet: the stretch pauses, nobody seen
        assert relay._phase == "paused"
        assert not relay._waived and not relay._gate.unseen_caller
        woke.clock.now += 1
        await _speak(woke)                                               # the TV, un-named, out of view
        assert relay._gate.reason == "not_in_view" and len(woke.clients) == 1
        await _confirmed_name(woke, relay)
        await relay._starting
        assert len(woke.clients) == 2                                    # the name still wakes 小慈 (case A)
        await _end(woke, running)
        assert woke.db.chat()["live"]["wake"] == {"case": "idle", "verified_at_seconds": None, "unseen_starts": 1}

    asyncio.run(scenario())


def test_without_the_gate_the_waiver_also_ends_at_the_first_pause(woke):
    async def scenario():
        woke.switch = woke.db.attention = False                          # the attention switch off: no gate
        wake.keep(TASK_ID, 7, b"".join(_wake_words()))
        relay, running = await _start(woke)
        await relay._starting
        await _step(woke, relay, live_session.QUIET_PAUSE_SECONDS + 1)
        assert relay._phase == "paused" and not relay._waived
        woke.clock.now += 1
        await _speak(woke)
        assert woke.robot.json()[-1] == NOT_SEEN and len(woke.clients) == 1   # camera first again
        await _end(woke, running)

    asyncio.run(scenario())


def test_a_wake_chat_nobody_answers_gives_up_its_waiver_after_the_time_limit(woke):
    async def scenario():
        relay, running = await _start(woke)                              # the name alone: nothing kept
        await _step(woke, relay, live_session.WAKE_WAIVER_SECONDS - 1)
        assert relay._waived and relay._gate.unseen_caller
        await _step(woke, relay, 1)
        assert not relay._waived and not relay._gate.unseen_caller
        await _speak(woke)
        assert relay._gate.reason == "not_in_view" and woke.clients == []
        await _end(woke, running)

    asyncio.run(scenario())


def test_a_stretch_still_running_at_the_time_limit_keeps_the_waiver_until_it_pauses(woke):
    async def scenario():
        wake.keep(TASK_ID, 7, b"".join(_wake_words()))
        relay, running = await _start(woke)
        await relay._starting
        for _ in range(6):                                               # 150 s of the caller talking from the kitchen
            await _step(woke, relay, 25)
            await _speak(woke)
            await _live(woke, _said("我還在說話"))
        assert relay._phase == "running" and relay._waived and relay._gate.unseen_caller
        await _step(woke, relay, live_session.QUIET_PAUSE_SECONDS + 1)
        assert relay._phase == "paused" and not relay._waived
        await _end(woke, running)

    asyncio.run(scenario())


# The warm start (live_session.WARM_START) is on in the server: with it, a wake chat whose words screened as a risk must
# still open no GPT-Live session at `ready` (_may_warm reads _wake_risk), so these run both ways
@pytest.mark.parametrize("warm_start", [False, True])
def test_words_said_with_the_name_that_screen_as_a_risk_start_no_stretch(woke, monkeypatch, warm_start):
    monkeypatch.setattr(live_session, "WARM_START", warm_start)

    async def scenario():
        wake.keep(TASK_ID, 7, _pcm(300, 2000), "小慈，我不想活了")
        relay, running = await _start(woke)
        await _over(woke, running)
        assert woke.clients == []                                        # GPT-Live never started, nor was warmed
        assert {"type": "say", "speech_text": conversation.speech_text(conversation.HELPLINE["zh-TW"], "zh-TW"),
                "reason": "risk", "clip": HELP_CLIP} in woke.robot.json()
        assert woke.robot.json()[-1] == {"type": "end", "reason": "risk", "risk": True}
        patient = [turn for turn in woke.db.turns if turn["role"] == "patient"]
        assert [(turn["text"], turn["flagged"]) for turn in patient] == [("小慈，我不想活了", True)]
        (alert,) = woke.alerts
        assert alert[2] == conversation.safety_alert_text(
            "Pearl", live_session.WAKE_QUOTE["zh-TW"].format(text="小慈，我不想活了"), "self_harm")
        assert woke.db.chat()["end_reason"] == "risk" and wake.take(TASK_ID, 7) is None

    asyncio.run(scenario())


@pytest.mark.parametrize("warm_start", [False, True])
def test_a_risk_marked_on_the_wake_task_blocks_even_when_its_words_are_gone(woke, monkeypatch, warm_start):
    monkeypatch.setattr(live_session, "WARM_START", warm_start)

    async def scenario():
        woke.db.risk = "overdose"                                        # wake.confirm's screen; the kept words expired
        relay, running = await _start(woke)
        await _over(woke, running)
        assert woke.clients == [] and woke.robot.json()[-1] == {"type": "end", "reason": "risk", "risk": True}
        (alert,) = woke.alerts
        assert alert[2] == conversation.safety_alert_text("Pearl", live_session.WAKE_QUOTE["zh-TW"].format(text=""),
                                                          "overdose")
        assert [turn for turn in woke.db.turns if turn["role"] == "patient"] == []

    asyncio.run(scenario())


def test_words_said_with_the_name_are_stored_and_judged_when_the_first_stretch_cannot_start(woke):
    async def scenario():
        woke.fail = "live_unavailable"
        wake.keep(TASK_ID, 7, _pcm(300, 2000), "小慈，幫我看今天的天氣")
        relay, running = await _start(woke)
        await _over(woke, running)
        assert ("patient", "小慈，幫我看今天的天氣") in woke.db.rows()      # the summary and later checks read them
        assert any(check[0] == "小慈，幫我看今天的天氣" for check in woke.checks)   # layer 2 judged them
        assert {"type": "say", "speech_text": conversation.speech_text(live_session.REPEAT_LINES["zh-TW"], "zh-TW"),
                "reason": "repeat", "clip": REPEAT_CLIP} in woke.robot.json()
        assert woke.robot.json()[-1]["type"] == "fallback"

    asyncio.run(scenario())


def test_a_slow_start_never_drops_the_words_said_with_the_name(woke):
    async def scenario():
        utterance = b"".join(_wake_words(wake.MAX_SECONDS))              # the longest the route takes
        wake.keep(TASK_ID, 7, utterance)
        woke.start_gate = asyncio.Event()
        relay, running = await _start(woke)
        assert relay._phase == "starting"
        await _mic(woke, [_pcm(5, 100)] * 140)                           # 14 s of microphone while GPT-Live starts
        woke.start_gate.set()
        await relay._starting
        (client,) = woke.clients
        assert b"".join(client.audio).startswith(utterance)
        await _end(woke, running)

    asyncio.run(scenario())


# ── the live relay: case A, a paused chat with the patient out of view ─────────────────────────────────────────────

@pytest.fixture
def paused_chat(woke):
    woke.db.wake_task = False                                           # an ordinary check-in chat
    return woke


async def _named(w, relay, text, word="Reachy"):
    """The patient, out of view, says the name and more (3 s of microphone); the spotter fires on it and the listener
    then transcribes the utterance as `text`. Returns the frames."""
    words = [_pcm(level, 100) for level in range(1, 31)]
    await _mic(w, words)
    named = w.clock.now
    w.side.events.append({"kind": "name", "word": word, "at": named, "start": named - 2.0})
    await _step(w, relay)
    assert w.clients == [] and relay._phase == "paused"                 # the spotter's hit alone starts nothing
    await _speak(w)                                                      # it goes on: no not_seen meanwhile
    assert NOT_SEEN not in w.robot.json()
    w.side.events.append({"kind": "segment", "start": named - 2.0, "end": named + 0.5, "side": False, "text": text,
                          "lang": "zh", "emotion": "NEUTRAL", "event": "Speech", "ms": 80})
    await _step(w, relay)
    return words


def test_a_confirmed_name_out_of_view_starts_a_stretch_without_a_sighting(paused_chat, caplog):
    async def scenario():
        relay, running = await _start(paused_chat)
        assert relay._wake_by_name and not relay._waived
        words = await _named(paused_chat, relay, "Rachie Min，我跌倒了")
        await relay._starting
        (client,) = paused_chat.clients
        assert client.audio == words[-23:]                               # from 0.3 s before the utterance's start
        assert wake.limiter.retry_after(7) == pytest.approx(30.0, abs=1.0)
        await _end(paused_chat, running)
        assert paused_chat.db.chat()["live"]["wake"] == {"case": "paused_chat", "verified_at_seconds": None,
                                                         "unseen_starts": 1}

    with caplog.at_level(logging.INFO):
        asyncio.run(scenario())
    assert "wake call (paused_chat) for patient 7: woke (word Reachy, 2.3 s of audio)" in caplog.text
    assert "跌倒" not in caplog.text


def test_the_users_own_call_out_of_view_confirms_the_spotters_hit_in_case_a_too(paused_chat):
    """「小次，你听到我的声音吗？」: how SenseVoice wrote the user's own call (17 Nov 2026), confirmed by its sound."""
    async def scenario():
        relay, running = await _start(paused_chat)
        await _named(paused_chat, relay, "小次，你听到我的声音吗？", word="小慈")
        await relay._starting
        assert len(paused_chat.clients) == 1 and relay._gate.false_names == 0
        await _end(paused_chat, running)

    asyncio.run(scenario())


def test_a_call_that_sounds_like_xiaoci_after_another_word_out_of_view_starts_nothing(paused_chat):
    """The sound rule is for the spotter's 小慈 alone: after a hit on Reachy, 小吃 is no name."""
    async def scenario():
        relay, running = await _start(paused_chat)
        await _named(paused_chat, relay, "小吃。", word="Reachy")
        assert paused_chat.clients == [] and relay._gate.false_names == 1
        await _end(paused_chat, running)

    asyncio.run(scenario())


def test_a_sound_alike_out_of_view_starts_nothing(paused_chat, caplog):
    async def scenario():
        relay, running = await _start(paused_chat)
        await _named(paused_chat, relay, "小词典在哪里？", word="小慈")
        # GPT-Live never heard it: no wait for its transcript (the second confirm is for a chat's stretch only)
        assert paused_chat.clients == [] and relay._gate.false_names == 1 and relay._confirming is None
        await _end(paused_chat, running)
        assert "wake" not in paused_chat.db.chat()["live"]

    with caplog.at_level(logging.INFO):
        asyncio.run(scenario())
    assert "wake call (paused_chat) for patient 7: not_confirmed (word 小慈)" in caplog.text


def test_with_the_switch_off_a_name_out_of_view_still_waits_for_the_camera(paused_chat):
    async def scenario():
        paused_chat.wake_switch = False
        relay, running = await _start(paused_chat)
        assert not relay._wake_by_name
        words = [_pcm(level, 100) for level in range(1, 31)]
        await _mic(paused_chat, words)
        now = paused_chat.clock.now
        paused_chat.side.events.append({"kind": "name", "word": "小慈", "at": now, "start": now - 2.0})
        paused_chat.side.events.append({"kind": "segment", "start": now - 2.0, "end": now + 0.5, "side": False,
                                        "text": "小慈，你在吗", "lang": "zh", "emotion": "NEUTRAL", "event": "Speech",
                                        "ms": 80})
        await _step(paused_chat, relay)
        assert paused_chat.clients == []
        await _end(paused_chat, running)

    asyncio.run(scenario())


def test_the_limiter_holds_a_name_out_of_view_too(paused_chat, caplog):
    async def scenario():
        wake.limiter.record(7, True)                                     # 小慈 woke from idle a moment ago
        relay, running = await _start(paused_chat)
        await _named(paused_chat, relay, "小慈，我跌倒了")
        assert paused_chat.clients == []
        await _end(paused_chat, running)

    with caplog.at_level(logging.INFO):
        asyncio.run(scenario())
    assert "wake call (paused_chat) for patient 7: wake_rate_limited (word Reachy)" in caplog.text


def test_a_named_risk_out_of_view_gets_the_help_line_before_anything_wakes(paused_chat):
    async def scenario():
        relay, running = await _start(paused_chat)
        await _named(paused_chat, relay, "小慈，" + SIDE_RISK)
        await _over(paused_chat, running)
        assert paused_chat.clients == []                                 # GPT-Live never started
        assert {"type": "say", "speech_text": conversation.speech_text(conversation.HELPLINE["zh-TW"], "zh-TW"),
                "reason": "risk", "clip": HELP_CLIP} in paused_chat.robot.json()
        assert paused_chat.robot.json()[-1] == {"type": "end", "reason": "risk", "risk": True}
        assert len(paused_chat.alerts) == 1 and wake.limiter.retry_after(7) is None   # no wake counted

    asyncio.run(scenario())


def test_a_name_said_twice_out_of_view_wakes_once_its_transcript_confirms_it(paused_chat):
    """「小慈，小慈，你在嗎」: the spotter fires twice before the one segment's transcript comes."""
    async def scenario():
        relay, running = await _start(paused_chat)
        await _mic(paused_chat, [_pcm(level, 100) for level in range(1, 31)])
        named = paused_chat.clock.now
        paused_chat.side.events.append({"kind": "name", "word": "小慈", "at": named - 1.0, "start": named - 2.0})
        await _step(paused_chat, relay)
        paused_chat.side.events.append({"kind": "name", "word": "小慈", "at": named, "start": named - 0.8})
        await _step(paused_chat, relay)
        assert paused_chat.clients == [] and relay._name_check["unseen"] == named - 2.0
        paused_chat.side.events.append({"kind": "segment", "start": named - 2.0, "end": named + 0.5, "side": False,
                                        "text": "小慈，小慈，你在嗎", "lang": "zh", "emotion": "NEUTRAL",
                                        "event": "Speech", "ms": 80})
        await _step(paused_chat, relay)
        await relay._starting
        assert len(paused_chat.clients) == 1
        await _end(paused_chat, running)

    asyncio.run(scenario())


def test_a_name_heard_while_the_gate_is_still_engaged_out_of_view_waits_for_its_transcript(paused_chat):
    async def scenario():
        relay, running = await _start(paused_chat)
        relay._gate.move(paused_chat.clock.now, ENGAGED, "followup")    # engaged from an earlier decision
        await _confirmed_name(paused_chat, relay)
        await relay._starting
        assert len(paused_chat.clients) == 1
        await _end(paused_chat, running)

    asyncio.run(scenario())


def test_turning_the_switch_off_mid_chat_stops_case_a(paused_chat):
    async def scenario():
        relay, running = await _start(paused_chat)
        assert relay._wake_by_name
        paused_chat.db.wake_switch = False
        await _step(paused_chat, relay, live_session.ACCESS_RECHECK_SECONDS)
        await relay._access_check
        assert paused_chat.db.wake_reads == 1 and not relay._wake_by_name
        await _confirmed_name(paused_chat, relay)
        assert paused_chat.clients == []
        await _end(paused_chat, running)

    asyncio.run(scenario())


def test_a_name_still_waiting_for_its_transcript_wakes_nothing_once_the_switch_went_off(paused_chat):
    async def scenario():
        relay, running = await _start(paused_chat)
        await _mic(paused_chat, [_pcm(level, 100) for level in range(1, 31)])
        named = paused_chat.clock.now
        paused_chat.side.events.append({"kind": "name", "word": "小慈", "at": named, "start": named - 2.0})
        await _step(paused_chat, relay)
        assert relay._name_check["unseen"] == named - 2.0                # waiting for SenseVoice
        paused_chat.db.wake_switch = False                               # switched off meanwhile
        await _step(paused_chat, relay, live_session.ACCESS_RECHECK_SECONDS)
        await relay._access_check
        paused_chat.side.events.append({"kind": "segment", "start": named - 2.0, "end": named + 0.5, "side": False,
                                        "text": "小慈，你在嗎", "lang": "zh", "emotion": "NEUTRAL", "event": "Speech",
                                        "ms": 80})
        await _step(paused_chat, relay)
        assert paused_chat.clients == []
        await _end(paused_chat, running)

    asyncio.run(scenario())


# ── the text chat ─────────────────────────────────────────────────────────────────────────────────────────────────────

def test_the_text_chat_of_a_wake_task_opens_with_wake_ack(robot):   # noqa: F811 (the conversation fixture)
    robot.db.task.update(reason="checkin", detail=json.dumps(wake.detail("r-3")))
    opened = _text_start(robot)
    assert opened["reply"] == ACK and opened["speech_text"] == "我在，有什么事吗？"
    robot.db.task.update(detail=None)                                    # any other check-in: the schedule reminder
    assert _text_start(robot)["reply"].startswith("我來提醒您查看用藥時間表")


def _wake_text_task(robot, risk=None, words=None):   # noqa: F811 (the conversation fixture)
    robot.db.task.update(reason="checkin", detail=json.dumps(wake.detail("r-4", risk)))
    if words is not None:
        wake.keep(str(robot.db.task["task_id"]), 7, _utterance(2.0), words)


def test_the_text_chat_answers_risky_wake_words_with_the_help_line(robot, monkeypatch):   # noqa: F811
    monkeypatch.setattr(wake, "_kept", {})
    _wake_text_task(robot, words="小慈，我不想活了")
    opened = _text_start(robot)
    helpline = conversation.HELPLINE["zh-TW"]
    assert (opened["reply"], opened["end"], opened["risk"]) == (helpline, True, True)
    assert [(t["role"], t["text"], t["flagged"]) for t in robot.db.turns] == [
        ("patient", "小慈，我不想活了", True), ("reachy", helpline, False)]
    (alert,) = robot.alerts
    assert alert["messages"][0]["text"] == conversation.safety_alert_text(
        "Pearl", live_session.WAKE_QUOTE["zh-TW"].format(text="小慈，我不想活了"), "self_harm")
    assert robot.db.conversations[opened["conversation_id"]]["risk_flag"] is True
    assert robot.prompts == [] and robot.checks == []                   # the words never reached a model
    assert wake.take(str(robot.db.task["task_id"]), 7) is None          # taken once


def test_the_text_chat_answers_a_risk_marked_on_the_wake_task_without_its_words(robot, monkeypatch):   # noqa: F811
    monkeypatch.setattr(wake, "_kept", {})
    _wake_text_task(robot, risk="overdose")                              # the kept words expired, the mark did not
    opened = _text_start(robot)
    assert (opened["reply"], opened["end"], opened["risk"]) == (conversation.HELPLINE["zh-TW"], True, True)
    assert [t["role"] for t in robot.db.turns] == ["reachy"]
    (alert,) = robot.alerts
    assert alert["messages"][0]["text"] == conversation.safety_alert_text(
        "Pearl", live_session.WAKE_QUOTE["zh-TW"].format(text=""), "overdose")
    assert alert["dedupe_prefix"].endswith(":wake")


def test_the_text_chat_stores_and_judges_the_words_said_with_the_name_and_asks_again(robot, monkeypatch):   # noqa: F811
    monkeypatch.setattr(wake, "_kept", {})
    _wake_text_task(robot, words="小慈，今天天氣怎麼樣")
    opened = _text_start(robot)
    repeat = live_session.REPEAT_LINES["zh-TW"]
    assert (opened["reply"], opened["end"], opened["risk"]) == (repeat, False, False)
    assert [(t["role"], t["text"], t["flagged"]) for t in robot.db.turns] == [
        ("patient", "小慈，今天天氣怎麼樣", False), ("reachy", repeat, False)]
    assert _eventually(lambda: any(check["late"] and check["history"] == [
        {"role": "patient", "text": "小慈，今天天氣怎麼樣"}] for check in robot.checks))   # layer 2 on the words
    assert robot.alerts == []
