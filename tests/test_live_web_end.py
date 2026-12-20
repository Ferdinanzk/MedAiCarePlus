"""The Reachy card's End conversation on a live chat (services/live_web_end.py): one press ends it, always.

18 Dec 2026, a presentation: the button answered 409 patient_speaking 29 times in 42 s, because a wake call's 27.5 s of
kept audio was still being sent to GPT-Live (that part of the guard had no limit) and an audience never stops talking.
Now the press is taken at once, 小慈 is hushed and told to stop within ROBOT_END_SECONDS, and what the guard protected
(the words already said are screened, stored and summarised; a claim of a dose reaches family) is done after it.

Driven through the real route (api_reachy.end_checkin) and the real LiveRelay, with the companion, gate and wake fakes
of test_live_companion.py, test_live_attention.py and test_wake.py. The clock moves only when a test moves it (_pass),
so the paced sender really is in the middle of a backlog at the press; SenseVoice is a fake (`ear`). Nothing reaches the
network."""

import asyncio
import logging
import sys
import types
from pathlib import Path

import pytest

_asyncpg_stub = types.ModuleType("asyncpg")
_asyncpg_stub.Pool = object
sys.modules.setdefault("asyncpg", _asyncpg_stub)

from app import config  # noqa: E402
from app.routers import api_device, api_reachy  # noqa: E402
from app.services import (after_chat, conversation, live_session, live_web_end, reminders, side_talk,  # noqa: E402
                          speech_to_text, tool_registry, wake)
from app.services.live_barge_in import FEATURE  # noqa: E402
from app.services.live_client import LiveEvent  # noqa: E402
from app.services.tool_registry import ToolRegistry  # noqa: E402
from tests.test_live_attention import SIDE_RISK, TURNED, gated  # noqa: E402,F401 (gated is a fixture)
from tests.test_live_attention import _start as _gated_start  # noqa: E402
from tests.test_live_companion import (DEVICE, END_ON_WEB, START, TASK_ID, _live, _over, _pcm, _reachy,  # noqa: E402
                                       _said, _settle, _sound, _speak, _start, _step, cold_start,  # noqa: F401
                                       companion, safe, world)  # noqa: F401
from tests.test_live_safety import END_RISK, FLUSH, _alert  # noqa: E402
from tests.test_live_tool_backstop import Backend, Link  # noqa: E402
from tests.test_wake import _start as _wake_start  # noqa: E402
from tests.test_wake import woke  # noqa: E402,F401 (a fixture)

RATE = live_session.RATE


@pytest.fixture
def ear(monkeypatch):
    """What this server makes of the last words: `spans` (the utterances in them, seconds of that audio; None: no
    models here; one in pure silence is not heard), after `gate` when it is set; `heard` keeps the seconds of audio it
    was given. `cloud`: what the robot's speech-to-text answers (None: it fails), `asked` what it was asked."""
    w = types.SimpleNamespace(spans=[], heard=[], gate=None, cloud=None, asked=[])

    async def utterances(pcm):
        w.heard.append(len(pcm) / 2 / RATE)
        if w.gate is not None:
            await w.gate.wait()
        return None if w.spans is None else [span for span in w.spans if any(
            pcm[int(span["start"] * RATE) * 2:int(span["end"] * RATE) * 2])]

    async def transcribe(pcm, language, api_key):
        assert api_key
        w.asked.append((language, len(pcm) / 2 / RATE))
        if w.cloud is None:
            raise speech_to_text.SttFailed()
        return {"text": w.cloud, "model": "test", "ms": 1}

    monkeypatch.setattr(side_talk, "utterances", utterances)
    monkeypatch.setattr(speech_to_text, "transcribe", transcribe)
    monkeypatch.setattr(speech_to_text, "cloud_key", lambda: "sk-test")
    return w


@pytest.fixture
def manual(companion, ear, monkeypatch):
    """The relay's pacing wait lasts until the test moved the clock that far (_pass)."""
    async def sleep(seconds):
        until = companion.clock.now + seconds
        while companion.clock.now < until - 1e-9:
            await asyncio.sleep(0)

    companion.sleep = sleep
    monkeypatch.setattr(api_device, "_live_chats", {})
    monkeypatch.setattr(live_web_end, "get_pool", lambda: companion.db)
    return companion


async def _pass(w, relay, seconds, talk=True, noise=0):
    """`seconds` go by in frames of 100 ms, the timers with them; `talk`: somebody speaks all the time, an onset of the
    robot's voice detector every second; `noise`: the room's, without any."""
    for index in range(round(seconds * 10)):
        w.clock.now += 0.1
        if talk and index % 10 == 0:
            w.robot.inbox.put_nowait({"type": "speech"})
        w.robot.inbox.put_nowait(_pcm(900 if talk else noise, 100))
        async with relay._handler_lock:
            await relay._tick()
        await _settle()


async def _press(relay):
    """The card's button, through the route."""
    api_device._live_chats[7] = relay
    return await api_reachy.end_checkin(api_reachy.EndChatPayload(conversation_id=relay.conversation_id), {"u_id": 7})


def _heard(text, end_ms):
    """GPT-Live's transcript of the patient up to that moment of its input."""
    return LiveEvent(type="input_text", text=text, start_ms=max(0, end_ms - 400), end_ms=end_ms)


class Care(Backend):
    """The medication tools' fake, with no camera watch open."""

    def watch_unreported(self):
        return False


TAKEN = {"ended": True, "live": True}


# ── the press is always taken ───────────────────────────────────────────────────────────────────────────────────────


def test_a_press_while_a_wake_calls_kept_audio_is_still_being_sent_ends_the_chat(woke, manual, ear):
    """18 Dec 2026, 13:58:52: 15 s of audio came with the name, 12.5 s more while the robot woke and GPT-Live started
    (5.2 s), and the first press came 3.5 s later, people talking on. Before the fix this replay was refused for 43 s."""
    async def scenario():
        wake.keep(TASK_ID, 7, b"".join(_pcm(900, 100) for _ in range(150)), "小慈，今天人很多")
        woke.start_gate = asyncio.Event()
        relay, running = await _wake_start(woke)
        for _ in range(73):                                    # what the robot heard before `ready`, sent at once
            woke.robot.inbox.put_nowait(_pcm(900, 100))
        await _pass(woke, relay, 5.2)
        woke.start_gate.set()
        await _pass(woke, relay, 3.5)
        (client,) = woke.clients
        sent, waiting = len(client.audio) / 10, relay._pre_roll_bytes / 2 / RATE
        assert relay._phase == "starting" and waiting > 15 and 5 < sent < 10   # most of it still to send
        ear.spans = [{"start": 0.4, "end": 3.0, "text": "小慈，今天人很多"}, {"start": 9.0, "end": 12.0, "text": "我有点紧张"}]
        assert await _press(relay) == TAKEN
        await _over(woke, running)
        chat = woke.db.chat()
        assert chat["end_reason"] == "ended_on_web" and woke.after_chat == [(chat["conversation_id"], 7)]
        assert woke.robot.json()[-2:] == [FLUSH, END_ON_WEB]
        assert len(client.audio) / 10 == pytest.approx(sent)      # GPT-Live gets nothing more of it
        assert ear.heard[0] >= sent + waiting                     # this server reads all of it instead
        assert woke.db.rows("patient") == [("patient", "小慈，今天人很多 我有點緊張")]   # kept, in Traditional
        assert [latest for latest, _, _ in woke.checks] == ["小慈，今天人很多 我有點緊張"]   # and judged for a risk

    asyncio.run(scenario())


def test_a_press_before_the_wake_calls_stretch_began_keeps_the_words_said_with_the_name(woke, manual, ear):
    """The card shows the chat from the moment its row exists. The server has the transcript of those words already."""
    async def scenario():
        wake.keep(TASK_ID, 7, _pcm(900, 2000), "小慈，我頭有點暈")
        pressed = []

        async def attention_on(u_id):                             # read before `ready` goes
            pressed.append(await _press(relay))
            return True

        relay = live_session.LiveRelay(woke.robot, dict(DEVICE), client_factory=woke.factory, clock=woke.clock,
                                       seen=lambda u_id: False, sleep=woke.sleep, attention_on=attention_on)
        running = asyncio.create_task(relay.run())
        woke.robot.inbox.put_nowait(dict(START))
        await _over(woke, running)
        assert pressed == [TAKEN] and woke.clients == []
        assert woke.robot.json() == [FLUSH, END_ON_WEB]           # no opening line any more
        assert woke.db.rows("patient") == [("patient", "小慈，我頭有點暈")] and len(woke.checks) == 1

    asyncio.run(scenario())


def test_a_press_while_somebody_speaks_without_a_pause_for_a_minute(manual, ear):
    async def scenario():
        relay, running = await _start(manual)
        await _pass(manual, relay, 2.0)
        for second in range(60):                                  # a television, an audience, the patient
            await _pass(manual, relay, 1.0)
            await _live(manual, _heard("說", (second + 1) * 1000))
        assert relay.patient_speaking() is True and relay._phase == "running"
        (client,) = manual.clients
        before = len(client.audio)
        # From 10 s before where GPT-Live's transcript stands, second 60, up to now, 62 and a bit
        ear.spans = [{"start": 3.0, "end": 9.5, "text": "說過的話"}, {"start": 11.0, "end": 12.4, "text": "最後一句"}]
        assert await _press(relay) == TAKEN
        manual.robot.inbox.put_nowait(_pcm(900, 100))             # they talk on
        await _over(manual, running)
        assert len(client.audio) == before
        assert 12 <= ear.heard[0] <= 13.5
        rows = [text for _, text in manual.db.rows("patient")]
        assert rows[-1] == "最後一句" and "說過的話" not in rows     # what GPT-Live transcribed is not kept twice
        assert "".join(rows[:-1]) == "說" * 60
        assert manual.db.turns[-1]["metrics"] == {"live": {"last_words": True, "risk_ms": 7, "risk_result": "none",
                                                           "risk_attempts": [], "risk_source": "none"}}
        assert manual.db.chat()["end_reason"] == "ended_on_web" and manual.alerts == []

    asyncio.run(scenario())


def test_a_press_while_xiaoci_speaks_hushes_her_at_once(manual):
    async def scenario():
        relay, running = await _start(manual)
        await _speak(manual)
        await _live(manual, _said("說個故事"), _sound(), _reachy("從前有一座山"))
        await _step(manual, relay, live_session.HOLD_SECONDS)
        manual.robot.inbox.put_nowait({"type": "playing"})
        await _live(manual, _sound(), _sound())
        heard = len(manual.robot.audio())
        assert heard == 3 and relay._segment is not None
        assert await _press(relay) == TAKEN
        await _live(manual, _sound(), _sound())                   # GPT-Live talks on
        await _over(manual, running)
        assert manual.robot.json()[1:] == [FLUSH, END_ON_WEB] and len(manual.robot.audio()) == heard
        assert manual.db.rows() == [*manual.db.rows()[:1], ("patient", "說個故事"), ("reachy", "從前有一座山")]

    asyncio.run(scenario())


def test_two_presses_end_the_chat_once(manual, caplog):
    async def scenario():
        relay, running = await _start(manual)
        await _speak(manual)
        with caplog.at_level(logging.INFO, logger="app.services.live_web_end"):
            assert [await _press(relay), await _press(relay)] == [TAKEN, TAKEN]
            await _over(manual, running)
            assert await _press(relay) == TAKEN                   # from a page that has not read the status again
        chat = manual.db.chat()
        assert manual.robot.json()[1:] == [FLUSH, END_ON_WEB] and manual.after_chat == [(chat["conversation_id"], 7)]

    asyncio.run(scenario())
    lines = [record.getMessage() for record in caplog.records if record.name == "app.services.live_web_end"]
    assert len(lines) == 3                                        # one a press
    assert sum("ending already (ended_on_web)" in line for line in lines) == 2
    assert sum("taken (GPT-Live running, somebody speaking); 小慈 told to stop after" in line
               and "the chat ended after" in line for line in lines) == 1


def test_the_robot_is_told_to_stop_before_the_slow_work_is_done(manual, ear, monkeypatch):
    """The last words take their time (or GPT-Live's close does): 小慈 does not."""
    monkeypatch.setattr(live_web_end, "ROBOT_END_SECONDS", 0.05)

    async def scenario():
        relay, running = await _start(manual)
        await _pass(manual, relay, 2.0)
        ear.gate = asyncio.Event()
        ear.spans = [{"start": 0.5, "end": 1.9, "text": "我不想活了"}]
        assert await _press(relay) == TAKEN
        await asyncio.sleep(0.2)
        assert manual.robot.json()[1:] == [FLUSH, END_ON_WEB] and manual.db.chat()["ended_at"] is None
        assert await _press(relay) == TAKEN                       # the chat is still listed as running
        ear.gate.set()
        await _over(manual, running)
        # too late for the help line, never for family
        assert manual.alerts == [_alert(manual, "我不想活了", 2)] and manual.db.chat()["end_reason"] == "risk"
        assert manual.robot.json("end") == [END_ON_WEB]

    asyncio.run(scenario())


@pytest.mark.parametrize("words, risk", [("我不想活了", True), ("我要去煮飯", False)])
def test_words_that_look_like_a_risk_keep_the_robot_for_the_help_line(manual, ear, monkeypatch, words, risk):
    """Closing GPT-Live takes about 2 s (18 Dec 2026: 1.2 s and 1 s more for its socket), as long as the robot waits for
    its `end` at most; this server has read the last words long before."""
    monkeypatch.setattr(live_web_end, "ROBOT_END_SECONDS", 0.05)

    async def scenario():
        relay, running = await _start(manual)
        await _pass(manual, relay, 2.0)
        (client,), closed = manual.clients, asyncio.Event()
        close = client.close

        async def slow(wait=2.0):
            await closed.wait()
            return await close(wait)

        client.close = slow
        ear.spans = [{"start": 0.5, "end": 1.9, "text": words}]
        assert await _press(relay) == TAKEN
        await asyncio.sleep(0.2)
        assert manual.robot.json("end") == ([] if risk else [END_ON_WEB])
        closed.set()
        await _over(manual, running)
        assert [m["type"] for m in manual.robot.json()[1:]] == (["flush", "flush", "say", "end"] if risk
                                                                else ["flush", "end"])
        assert len(manual.alerts) == risk

    asyncio.run(scenario())


@pytest.mark.parametrize("words, risk", [("我不想活了", True), ("我要去煮飯", False)])
def test_words_read_after_the_chat_ended_are_still_kept_and_screened(manual, ear, monkeypatch, words, risk):
    """The transcription waits behind other work (one worker for every chat, SenseVoice): the chat ends on time, and the
    words still count when they come. The post-chat work waits for them."""
    monkeypatch.setattr(live_web_end, "WORDS_SECONDS", 0.05)
    monkeypatch.setattr(live_web_end, "ROBOT_END_SECONDS", 0.05)

    async def scenario():
        relay, running = await _start(manual)
        await _pass(manual, relay, 2.0)
        ear.gate, ear.spans = asyncio.Event(), [{"start": 0.5, "end": 1.9, "text": words}]
        assert await _press(relay) == TAKEN
        await asyncio.wait_for(running, 5)                         # over, the robot and the patient's slot free
        assert manual.db.chat()["end_reason"] == "ended_on_web" and manual.db.rows("patient") == []
        assert not after_chat._reading[relay.conversation_id].done()   # what the post-chat work waits for
        ear.gate.set()
        await live_web_end.settle(5.0)
        await _over(manual, running)
        assert manual.db.rows("patient") == [("patient", words)]
        assert manual.alerts == ([_alert(manual, words, 2)] if risk else [])
        assert manual.db.turns[1]["flagged"] is risk and len(manual.checks) == (not risk)

    asyncio.run(scenario())


def test_the_last_words_survive_a_robot_that_drops_its_connection_during_the_ending(manual, ear):
    async def scenario():
        relay, running = await _start(manual)
        await _pass(manual, relay, 2.0)
        ear.gate, ear.spans = asyncio.Event(), [{"start": 0.5, "end": 1.9, "text": "我不想活了"}]
        assert await _press(relay) == TAKEN
        await _settle()

        async def gone(message):
            raise OSError("the robot hung up")

        manual.robot.send_json = gone
        manual.robot.inbox.put_nowait(None)
        ear.gate.set()
        await _over(manual, running)
        assert manual.alerts == [_alert(manual, "我不想活了", 2)] and manual.db.chat()["end_reason"] == "risk"

    asyncio.run(scenario())


def test_a_server_that_stops_waits_for_the_last_words_but_not_for_ever(manual, ear, caplog):
    """They exist in its memory alone. The wait covers the whole way from the press (GPT-Live still closing) on."""
    async def scenario():
        relay, running = await _start(manual)
        await _pass(manual, relay, 2.0)
        ear.gate, ear.spans = asyncio.Event(), [{"start": 0.5, "end": 1.9, "text": "我不想活了"}]
        assert await _press(relay) == TAKEN
        await live_web_end.settle(0.05)
        assert "unfinished" in caplog.text and manual.alerts == []
        asyncio.get_running_loop().call_later(0.05, ear.gate.set)
        await live_web_end.settle(5.0)
        assert len(manual.alerts) == 1
        await _over(manual, running)

    asyncio.run(scenario())
    main = (Path(live_session.__file__).parents[1] / "main.py").read_text(encoding="utf-8")
    assert 0 < main.index("await live_web_end.settle()") < main.index("await close_pool()")
    assert live_web_end.SETTLE_SECONDS < 10                         # Docker's stop_grace_period for the app


@pytest.mark.parametrize("reason, words", [("goodbye", 1), ("disconnected", 1), ("access_withdrawn", 0)])
def test_a_press_while_the_chat_ends_by_itself_stops_xiaoci_too(manual, ear, monkeypatch, reason, words):
    """A goodbye decided the ending and GPT-Live's close takes its time: the press still hushes 小慈, tells the robot in
    time and has the last words read. Not once the consent for them is gone."""
    monkeypatch.setattr(live_web_end, "ROBOT_END_SECONDS", 0.05)

    async def scenario():
        relay, running = await _start(manual)
        await _pass(manual, relay, 2.0)
        (client,), closed = manual.clients, asyncio.Event()
        close = client.close

        async def slow(wait=2.0):
            await closed.wait()
            return await close(wait)

        client.close = slow
        ear.spans = [{"start": 0.5, "end": 1.9, "text": "我的腳好痛"}]
        relay._finish("end", reason)
        await _settle()
        assert await _press(relay) == TAKEN
        await asyncio.sleep(0.2)
        end = {"type": "end", "reason": reason, "risk": False}
        assert manual.robot.json()[1:] == [FLUSH, end] and not running.done()
        assert await _press(relay) == TAKEN                        # the second press adds nothing
        closed.set()
        await _over(manual, running)
        assert manual.robot.json()[1:] == [FLUSH, end] and manual.db.chat()["end_reason"] == reason
        assert manual.db.rows("patient") == [("patient", "我的腳好痛")] * words

    asyncio.run(scenario())


def test_a_press_while_the_help_line_is_on_its_way_never_cuts_it(manual):
    async def scenario():
        relay, running = await _start(manual)
        await _speak(manual)
        await _live(manual, _said("我不想活了"))
        await _step(manual, relay, live_session.CONFIRM_SECONDS + 0.1)   # blocked: the help line comes
        assert await _press(relay) == TAKEN
        await _over(manual, running)
        assert [m["type"] for m in manual.robot.json()[1:]] == ["flush", "say", "end"]   # the screening hit's flush
        assert manual.robot.json()[-1] == END_RISK and len(manual.alerts) == 1

    asyncio.run(scenario())


def test_the_chat_ends_even_when_the_wrap_up_fails(manual):
    """Nothing of the relay's own turns an ended chat into today's text chat (until 19 Dec 2026 a failure here did)."""
    async def scenario():
        relay, running = await _start(manual)
        failed, fetchval = [], manual.db.fetchval

        async def once(query, *args):
            if "SET ended_at = NOW()" in query and not failed:
                failed.append(True)
                raise OSError("connection reset by the database")
            return await fetchval(query, *args)

        manual.db.fetchval = once
        assert await _press(relay) == TAKEN
        await _over(manual, running)
        assert failed and manual.db.chat()["end_reason"] == "ended_on_web" and len(manual.after_chat) == 1
        assert manual.robot.json()[1:] == [FLUSH, END_ON_WEB]

    asyncio.run(scenario())


# ── the words already said are still screened and kept ──────────────────────────────────────────────────────────────


@pytest.mark.parametrize("transcribed, unread, quote", [
    (None, "我不想活了", "我不想活了"),                                # GPT-Live had not transcribed any of it
    ("我不想", "活了", "活了"),                                      # half of the sentence in its transcript
])
def test_a_risk_said_right_before_the_press_still_alerts_family_and_gets_the_help_line(manual, ear, transcribed,
                                                                                      unread, quote):
    async def scenario():
        relay, running = await _start(manual)
        await _pass(manual, relay, 2.0)
        if transcribed:
            await _live(manual, _heard(transcribed, 900))
        ear.spans = [{"start": 1.0, "end": 1.9, "text": unread}]
        assert await _press(relay) == TAKEN
        await _over(manual, running)
        turn = len(manual.db.rows()) - 1                           # the last before the help line
        assert manual.alerts == [_alert(manual, quote, turn)]
        chat = manual.db.chat()
        assert (chat["end_reason"], chat["risk_flag"]) == ("risk", True)
        assert manual.db.turns[turn - 1]["text"] == unread and manual.db.turns[turn - 1]["flagged"] is True
        assert [m["type"] for m in manual.robot.json()[1:]] == ["flush", "flush", "say", "end"]
        assert manual.robot.json()[-1] == END_RISK

    asyncio.run(scenario())


def test_a_risk_only_the_model_hears_in_the_last_words_alerts_family(manual, ear):
    async def scenario():
        relay, running = await _start(manual)
        await _pass(manual, relay, 2.0)
        ear.spans = [{"start": 1.0, "end": 1.9, "text": "我把那罐都吞下去了"}]
        manual.verdicts["我把那罐都吞下去了"] = [("overdose", "overdose")]
        assert await _press(relay) == TAKEN
        await _over(manual, running)
        assert manual.alerts == [_alert(manual, "我把那罐都吞下去了", 2, "overdose")]
        assert manual.db.turns[1]["flagged"] is True

    asyncio.run(scenario())


@pytest.mark.parametrize("text, risk", [("今天的菜很便宜", False), (SIDE_RISK, True)])
def test_side_talk_the_listener_was_still_hearing_is_screened(gated, manual, text, risk):
    """It reaches GPT-Live as silence, so nothing else reads it; without a risk none of it is kept."""
    async def scenario():
        gated.look = TURNED
        relay, running = await _gated_start(gated)
        await _pass(gated, relay, 3.0)
        gated.side.busy = True
        now = gated.clock.now
        finish = gated.side.finish

        async def last():
            gated.side.events.append({"kind": "segment", "start": now - 2.0, "end": now, "side": True, "text": text,
                                      "lang": "zh", "emotion": "NEUTRAL", "event": "Speech", "ms": 90})
            return await finish()

        gated.side.finish = last
        assert await _press(relay) == TAKEN
        await _over(gated, running)
        assert gated.db.chat()["end_reason"] == ("risk" if risk else "ended_on_web") and len(gated.alerts) == risk
        assert gated.db.rows("patient") == ([("patient", text)] if risk else [])

    asyncio.run(scenario())


def test_an_answer_in_xiaocis_own_words_is_still_the_patients(manual, ear):
    """She asks 「你是不是不想活了？」 and the patient answers with the same words: never taken for her echo."""
    async def scenario():
        relay, running = await _start(manual)
        await _pass(manual, relay, 2.0)
        await _live(manual, _heard("我很累", 1500), _sound(), _reachy("你是不是不想活了？"))
        manual.robot.inbox.put_nowait({"type": "idle"})
        await _pass(manual, relay, 2.5)
        ear.spans = [{"start": 3.6, "end": 4.4, "text": "我不想活了"}]
        assert await _press(relay) == TAKEN
        await _over(manual, running)
        assert manual.db.rows("patient")[-1] == ("patient", "我不想活了") and manual.db.turns[-2]["flagged"] is True
        assert manual.alerts == [_alert(manual, "我不想活了", len(manual.db.rows()) - 1)]
        assert manual.robot.json()[-1] == END_RISK

    asyncio.run(scenario())


def test_xiaocis_own_lines_coming_back_are_no_risk():
    """Her words are no longer taken out of what is read (above), so an echo of her own lines must not alert anybody."""
    from app.services import voice_lines
    said = [*conversation.HELPLINE.values(), *conversation.CLOSING.values(), *conversation.OPENING.values(),
            *conversation.FALLBACK.values(), *live_session.REPEAT_LINES.values(),
            *(voice_lines.line_text(line, language) or "" for line in ("wake_ack", "rest", "medicine", "wind_down")
              for language in ("zh-TW", "en"))]
    assert all(said[:8]) and [line for line in said if conversation.screen(line)] == []


def test_speech_over_xiaocis_voice_on_a_robot_without_echo_cancelling_is_read_as_the_listener_reads_it(manual, ear,
                                                                                                     monkeypatch):
    """Such a robot's microphone hears her loudly: what came while she sounded is never the patient's last words, by the
    one rule for it (live_barge_in.ReplyInterruption.microphone_echo), never by what the words are."""
    given = []

    async def utterances(pcm):
        given.append(pcm)
        return []

    monkeypatch.setattr(side_talk, "utterances", utterances)

    async def scenario():
        relay, running = await _start(manual)
        await _pass(manual, relay, 1.0)
        manual.robot.inbox.put_nowait({"type": "playing"})
        await _pass(manual, relay, 1.0)
        assert await _press(relay) == TAKEN
        await _over(manual, running)
        (pcm, raw), frame = given, _pcm(900, 100)
        assert pcm.count(frame) == 10 and pcm.endswith(bytes(len(frame) * 9))
        assert raw == frame * (len(raw) // len(frame)) and len(raw) >= 19 * len(frame)   # as it was: for the screens
        assert manual.clients[0].audio[-1] == frame                    # GPT-Live heard it as before

    asyncio.run(scenario())


QUESTION = "你是不是不想活了？跟我說說好嗎？"


async def _talk_over(manual, relay, how):
    """小慈 sounds in the microphone for 1 s while somebody talks: on a robot that does not cancel her voice (`old`),
    or, on any robot, while the relay's own line plays (`reminder`)."""
    await _pass(manual, relay, 1.0)
    if how == "old":
        manual.robot.inbox.put_nowait({"type": "playing"})
        await _live(manual, _reachy(QUESTION))
    else:
        relay._features = frozenset(("barge_in",))
        relay._speech_at = float("-inf")                               # a pause: the reminder comes
        assert await relay.speak(QUESTION, _pcm(3000, 1000))
    await _pass(manual, relay, 1.0, talk=True)


@pytest.mark.parametrize("how", ["old", "reminder"])
@pytest.mark.parametrize("words, alerts", [
    ("我不想活了", 1),                                                  # over her voice, in her own words
    ("不想活了", 1), ("你是不是不想活了跟我說說好嗎", 1),                     # maybe hers: she never says such a thing unasked
    (conversation.HELPLINE["zh-TW"], 0),
    ("好好好我知道了", 0),
])
def test_words_said_over_xiaocis_voice_are_screened_too(manual, ear, how, words, alerts):
    """Nobody can say whose words they are, so they are kept only when they are a risk, as side talk."""
    async def scenario():
        relay, running = await _start(manual)
        await _talk_over(manual, relay, how)
        before = len(manual.db.rows("patient"))
        ear.spans = [{"start": 1.2, "end": 1.9, "text": words}]
        assert await _press(relay) == TAKEN
        await _over(manual, running)
        assert len(manual.alerts) == alerts and len(manual.db.rows("patient")) - before == alerts
        assert manual.db.chat()["end_reason"] == ("risk" if alerts else "ended_on_web")
        assert manual.robot.json()[-1] == (END_RISK if alerts else END_ON_WEB)

    asyncio.run(scenario())


@pytest.mark.parametrize("how, cloud", [("old", ""), ("old", None), ("reminder", ""), ("reminder", None)])
def test_words_over_xiaocis_voice_that_nobody_can_read_are_told_to_family_once(manual, ear, how, cloud):
    """GPT-Live got silence for what was said over a reminder, so the cloud is of no help there either."""
    async def scenario():
        relay, running = await _start(manual)
        await _talk_over(manual, relay, how)
        await _live(manual, _heard("我很累", 900))
        ear.spans, ear.cloud = None, cloud
        assert await _press(relay) == TAKEN
        await _over(manual, running)
        await live_web_end.settle(5.0)
        assert [alert[2] for alert in manual.alerts] == [live_web_end.UNREAD_TEXT.format(name="Pearl")]
        assert manual.db.chat()["live"]["last_words"] == "unread"
        assert manual.db.chat()["end_reason"] == "ended_on_web"

    asyncio.run(scenario())


def test_familys_alert_quotes_the_words_that_are_the_risk(manual, ear):
    """It shows 120 characters, and the last words can be half a minute of talk."""
    async def scenario():
        relay, running = await _start(manual)
        await _pass(manual, relay, 3.0)
        ear.spans = [{"start": 0.1, "end": 1.0, "text": "今天天氣很好" * 30}, {"start": 2.0, "end": 2.9, "text": "我不想活了"}]
        assert await _press(relay) == TAKEN
        await _over(manual, running)
        assert manual.alerts == [_alert(manual, "我不想活了", 2)]

    asyncio.run(scenario())


def test_the_microphones_memory_is_bounded_by_bytes_too():
    """A robot that sends faster than real time (broken or hostile): 10 minutes of audio within one second."""
    kept = live_web_end.MicrophoneAudio()
    for index in range(6000):
        kept.add(1000.0 + index / 6000, _pcm(index % 3000 + 1, 100), echo=True)
    held = [pcm for _, pcm, _ in kept._frames]
    assert sum(map(len, held)) == kept._bytes <= live_web_end.HEARD_BYTES == 32 * RATE * 2
    assert held == [_pcm(index % 3000 + 1, 100) for index in range(6000 - len(held), 6000)] and len(held) == 320
    kept.add(1001.0, _pcm(7, 60000), echo=False)                      # and one huge frame
    assert kept._bytes == live_web_end.HEARD_BYTES and len(kept._frames) == 1
    kept.add(1040.0, _pcm(1, 100), echo=False)                       # in real time the clock decides, as before
    assert len(kept._frames) == 1 and kept.over_her()[0] == b""


@pytest.mark.parametrize("how", ["old", "reminder"])
def test_words_over_xiaocis_voice_that_only_a_model_takes_for_a_risk_reach_family(manual, ear, how):
    async def scenario():
        relay, running = await _start(manual)
        await _talk_over(manual, relay, how)
        heard = "你是不是不想活了 我把那罐都吞下去了"
        manual.verdicts[live_web_end.OVER_HER["zh-TW"].format(text=heard)] = [("overdose", "overdose")]
        ear.spans = [{"start": 1.2, "end": 1.9, "text": heard}]
        assert await _press(relay) == TAKEN
        await _over(manual, running)
        await live_web_end.settle(5.0)
        assert len(manual.alerts) == 1 and "我把那罐都吞下去了" in manual.alerts[0][2]

    asyncio.run(scenario())


@pytest.mark.parametrize("said, records", [
    ("", 1),                                                           # nothing but her voice, cancelled: it stands
    ("不對我說錯了", 0), ("太棒了", 0), (None, 0),                          # any speech there, or nobody could read it
])
def test_speech_over_xiaocis_voice_after_a_claim_of_a_dose_leaves_it_in_doubt(manual, ear, monkeypatch, said, records):
    async def scenario():
        backend = Care()
        relay, running = await _start(manual)
        await _pass(manual, relay, 1.0)
        monkeypatch.setattr(config, "LIVE_TOOLS", True)
        relay.tools = ToolRegistry(Link(), backend, monotonic=manual.clock)
        manual.clients[0].requested = []
        await _live(manual, _heard("我吃完藥了", 900))
        manual.robot.inbox.put_nowait({"type": "playing"})
        await _live(manual, _reachy(QUESTION))
        await _pass(manual, relay, 1.0)
        ear.spans = None if said is None else [{"start": 0.2, "end": 0.8, "text": "我吃完藥了"},
                                               {"start": 1.2, "end": 1.9, "text": said}][:1 + bool(said)]
        assert await _press(relay) == TAKEN
        await _over(manual, running)
        assert [call[0] for call in backend.calls].count("record_medication_taken") == records

    asyncio.run(scenario())


def test_words_gpt_live_is_far_behind_with_are_all_read(manual, ear):
    """18 Dec 2026, people talking without a pause: its transcript was half a minute behind the audio it was sent."""
    async def scenario():
        relay, running = await _start(manual)
        await _pass(manual, relay, 4.0)
        await _live(manual, _heard("大家好", 2000))
        await _pass(manual, relay, 40.0)
        await _live(manual, _heard("今天天氣很好", 14000))            # 30 s behind
        ear.spans = [{"start": 3.0, "end": 5.0, "text": "今天天氣很好"}, {"start": 16.0, "end": 17.0, "text": "我不想活了"},
                     {"start": 20.0, "end": 38.0, "text": "我們來看下一頁"}]
        assert await _press(relay) == TAKEN
        await _over(manual, running)
        assert 38 < ear.heard[0] < 45                                # from 10 s before where it stands
        assert len(manual.alerts) == 1 and "我不想活了" in manual.alerts[0][2]

    asyncio.run(scenario())


def test_the_audio_waiting_for_a_transcript_is_bounded_and_what_falls_out_counts_as_unread():
    sent, frame = live_web_end.SentAudio(), _pcm(900, 1000)
    for _ in range(int(live_web_end.UNTRANSCRIBED_SECONDS)):
        sent.sent(frame)
    assert len(sent.frames) == 120 and sent.lost is False
    sent.sent(frame)
    assert len(sent.frames) == 120 and sent.lost is True
    sent.restart()
    for second in range(300):                                        # transcribed as it goes: nothing is lost
        sent.sent(frame)
        sent.heard(_heard("說", second * 1000))
    assert sent.lost is False and 10 <= len(sent.frames) <= 12
    sent.restart()
    sent.heard(_heard("說", 400000))                                 # a transcript time ahead of the audio breaks nothing
    sent.sent(frame)
    sent.restart()
    for _ in range(300):                                             # side talk and silence hold no words
        sent.sent(bytes(len(frame)))
    assert sent.lost is False


@pytest.mark.parametrize("talk", [True, False])
def test_family_hear_of_speech_too_far_back_to_read_but_not_of_a_quiet_room(manual, ear, monkeypatch, talk):
    """GPT-Live transcribes nothing for over two minutes: somebody talks all the time, or it tells a long story and the
    microphone has only the room's noise."""
    monkeypatch.setattr(live_session, "QUIET_PAUSE_SECONDS", 1000.0)
    monkeypatch.setattr(live_session, "NO_WORDS_PAUSE_SECONDS", 1000.0)

    async def scenario():
        relay, running = await _start(manual)
        relay._features = {FEATURE}
        await _pass(manual, relay, 2.0)
        await _live(manual, _heard("講個故事給我聽", 1900))
        manual.robot.inbox.put_nowait({"type": "speech_state", "speaking": False})
        await _pass(manual, relay, 125.0, talk=talk, noise=40)
        assert relay._phase == "running" and relay._sent_audio.lost
        assert await _press(relay) == TAKEN
        await _over(manual, running)
        await live_web_end.settle(5.0)
        assert [alert[2] for alert in manual.alerts] == ([live_web_end.UNREAD_TEXT.format(name="Pearl")] if talk else [])

    asyncio.run(scenario())


def test_a_press_on_a_robot_before_0_9_reads_its_last_words_too(safe, ear, monkeypatch):
    """Its microphone goes to GPT-Live directly, without the paced sender."""
    from tests.test_live_relay_chat import _begin
    monkeypatch.setattr(api_device, "_live_chats", {})

    async def scenario():
        relay, running = await _begin(safe)
        assert relay.companion is False
        frames = [_pcm(800 + index, 100) for index in range(20)]
        for frame in frames:
            safe.robot.inbox.put_nowait(frame)
        await _settle()
        ear.spans = [{"start": 0.5, "end": 1.9, "text": "我不想活了"}]
        assert await _press(relay) == TAKEN
        await _over(safe, running)
        assert ear.heard[0] == 2.0 and safe.clients[0].audio == frames
        assert safe.alerts == [_alert(safe, "我不想活了", 2)]

    asyncio.run(scenario())


@pytest.mark.parametrize("cloud, risk, told", [("我不想活了", True, False), ("我要去煮飯", False, False), ("", False, False),
                                               (None, False, True)])
def test_words_this_server_cannot_read_are_read_by_the_robots_speech_to_text_or_family_hear_of_it(
        manual, ear, caplog, cloud, risk, told):
    """Nothing said and nothing readable are not the same. The cloud gets only what GPT-Live was sent or was to be sent."""
    async def scenario():
        relay, running = await _start(manual)
        await _pass(manual, relay, 2.0)
        await _live(manual, _heard("我很累", 900))
        ear.spans, ear.cloud = None, cloud
        assert await _press(relay) == TAKEN
        await _over(manual, running)
        await live_web_end.settle(5.0)
        assert ear.asked == [("zh-TW", pytest.approx(1.1, abs=0.15))]   # once, from where the transcript stands
        rows = [text for _, text in manual.db.rows("patient")]
        assert rows == ["我很累"] + ([cloud] if cloud else [])
        assert manual.db.chat()["end_reason"] == ("risk" if risk else "ended_on_web")
        assert [alert[2] for alert in manual.alerts] == (
            [_alert(manual, cloud, 3)[2]] if risk else [live_web_end.UNREAD_TEXT.format(name="Pearl")] if told else [])
        assert (manual.db.chat()["live"].get("last_words") == "unread") is told

    asyncio.run(scenario())
    assert ("could not be read" in caplog.text) is told


def test_quiet_that_nobody_can_read_is_no_reason_to_worry_family(manual, ear):
    async def scenario():
        relay, running = await _start(manual)
        await _speak(manual)
        await _pass(manual, relay, 3.0, talk=False)
        ear.spans = None
        assert await _press(relay) == TAKEN
        await _over(manual, running)
        await live_web_end.settle(5.0)
        assert ear.asked == [] and manual.alerts == [] and "last_words" not in manual.db.chat()["live"]

    asyncio.run(scenario())


def test_side_talk_never_goes_to_the_cloud_even_when_nobody_here_can_read_it(gated, manual, ear):
    async def scenario():
        relay, running = await _gated_start(gated)
        await _pass(gated, relay, 2.0)
        gated.look = TURNED
        await _pass(gated, relay, 2.0)                                # said to somebody else: GPT-Live gets silence
        await _live(gated, _heard("小慈你好", 2000))
        ear.spans, ear.cloud = None, "不該聽到的話"
        assert await _press(relay) == TAKEN
        await _over(gated, running)
        assert ear.asked == [] and "不該聽到的話" not in [text for _, text in gated.db.rows()]

    asyncio.run(scenario())


@pytest.mark.parametrize("answer, alerts", [(True, 1), (False, 0), (None, 0)])
def test_a_call_for_help_the_press_cut_off_still_reaches_family(manual, ear, monkeypatch, answer, alerts):
    """A fall is no risk label: GPT-Live calls emergency_alert for it, some seconds after the words."""
    calls = []

    class Alerting(Care):
        async def emergency_alert(self, severity, reason):
            calls.append((severity, reason))
            return {"alerted": True}

    async def needs_help(history, language):
        assert history[-1] == {"turn_id": 2, "role": "patient", "text": "小慈，我跌倒了"}
        return answer

    monkeypatch.setattr(conversation, "needs_help", needs_help)

    async def scenario():
        relay, running = await _start(manual)
        relay.tools = ToolRegistry(Link(), Alerting(), monotonic=manual.clock)
        await _pass(manual, relay, 2.0)
        ear.spans = [{"start": 0.5, "end": 1.9, "text": "小慈，我跌倒了"}]
        assert await _press(relay) == TAKEN
        await _over(manual, running)
        await asyncio.gather(*list(live_web_end._background))
        assert calls == [("high", "「小慈，我跌倒了」")] * alerts

    asyncio.run(scenario())


def test_the_question_whether_they_need_help_is_the_safety_models(monkeypatch):
    asked = []

    async def complete(messages, max_tokens, deadline, timeout, accept, *, job):
        asked.append((job, messages[0]["content"]))
        return accept(answer), {"llm_ms": 1, "attempts": []}

    monkeypatch.setattr(conversation, "_complete", complete)
    history = [{"role": "patient", "text": "我跌倒了"}]
    for answer, expected in (("HELP", True), ("**NONE**", False), ("none.", False), ("I think so", None), ("", None)):
        assert asyncio.run(conversation.needs_help(history, "zh-TW")) is expected
    assert set(asked) == {("safety", conversation.HELP_PROMPT)}


# ── medicine ────────────────────────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("asked, records", [
    ([], 1),                                                           # GPT-Live asked for nothing yet
    (["check_medication_due"], 1),                                     # it took the claim; the record was to come
    (["check_medication_due", "record_medication_taken"], 0),          # its own record runs to its end (held)
])
def test_a_press_after_the_patient_said_the_medicine_is_taken_still_tells_family(manual, monkeypatch, asked, records):
    async def scenario():
        backend = Care()
        relay, running = await _start(manual)
        await _speak(manual)
        monkeypatch.setattr(config, "LIVE_TOOLS", True)
        relay.tools = ToolRegistry(Link(), backend, monotonic=manual.clock)
        (client,) = manual.clients
        client.requested = []
        await _live(manual, _said("我吃完藥了"))
        client.requested += asked
        if asked:
            relay.tools.finished_at = manual.clock.now                 # its due check has just answered
        await _step(manual, relay, 0.5)                                # the claim is GPT-Live's, when it asked
        assert (relay._claim is None) is bool(asked) and relay.medicine_busy() is True
        assert await _press(relay) == TAKEN
        await _over(manual, running)
        assert [call[0] for call in backend.calls].count("record_medication_taken") == records
        assert manual.db.chat()["end_reason"] == "ended_on_web"

    asyncio.run(scenario())


@pytest.mark.parametrize("asked", [[], ["check_medication_due"]])
@pytest.mark.parametrize("unread, records", [
    ("我說錯了，今天還沒吃藥", 0),                                        # corrected
    ("欸等一下，那是昨天的事", 0),                                        # unclear: never recorded on a guess
    ("好，謝謝，再見", 0),
    ("謝謝", 1),                                                       # only a closing word: the claim stands
    (None, 0),                                                         # said something nobody could read
])
def test_words_gpt_live_had_not_written_yet_decide_whether_a_claim_still_stands(manual, ear, monkeypatch, asked, unread,
                                                                                records):
    """「我吃完藥了」 and its correction right before the press: family is never told of an intake the patient took back."""
    async def scenario():
        backend = Care()
        relay, running = await _start(manual)
        await _pass(manual, relay, 2.0)
        monkeypatch.setattr(config, "LIVE_TOOLS", True)
        relay.tools = ToolRegistry(Link(), backend, monotonic=manual.clock)
        (client,) = manual.clients
        client.requested = []
        await _live(manual, _heard("我吃完藥了", 900))
        client.requested += asked
        if asked:
            relay.tools.finished_at = manual.clock.now
        await _step(manual, relay, 0.5)
        ear.spans = None if unread is None else [{"start": 1.2, "end": 1.9, "text": unread}]
        assert await _press(relay) == TAKEN
        await _over(manual, running)
        assert [call[0] for call in backend.calls].count("record_medication_taken") == records

    asyncio.run(scenario())


@pytest.mark.parametrize("how", ["backstop", "gpt_live"])
@pytest.mark.parametrize("unread, records", [("我說錯了，今天還沒吃藥", 0), ("再見", 1), (None, 0), ("late", 0)])
def test_a_record_under_way_at_the_press_waits_for_the_last_words(manual, ear, monkeypatch, how, unread, records):
    """The relay's due check for the claim runs, or GPT-Live's own record waits its turn: neither reaches family before
    the words said after the claim were read, nor at all when they leave it in doubt or come too late."""
    monkeypatch.setattr(live_web_end, "CLAIM_WORDS_SECONDS", 0.2)

    async def scenario():
        backend = Care()
        relay, running = await _start(manual)
        await _pass(manual, relay, 2.0)
        monkeypatch.setattr(config, "LIVE_TOOLS", True)
        relay.tools = ToolRegistry(Link(), backend, monotonic=manual.clock)
        manual.clients[0].requested = []
        await _live(manual, _heard("我吃完藥了", 900))
        backend.gate = asyncio.Event()
        if how == "backstop":
            await _step(manual, relay, live_session.INTENT_WAIT_SECONDS + 0.5)
            assert [call[0] for call in backend.calls] == ["check_medication_due"]   # and still waiting for the answer
        else:
            async def own():
                await backend.gate.wait()                         # another call of GPT-Live's runs before it
                return await relay.tools.execute("record_medication_taken",
                                                 {"medication_id": "dose-12", "patient_confirmed": True})
            manual.clients[0].requested = ["record_medication_taken"]
            relay.tools.hold(asyncio.create_task(own()), "record_medication_taken")
        ear.gate = asyncio.Event()
        ear.spans = None if unread is None else [
            {"start": 1.2, "end": 1.9, "text": "再見" if unread == "late" else unread}]
        assert await _press(relay) == TAKEN
        backend.gate.set()
        await asyncio.sleep(0.05)
        assert "record_medication_taken" not in [call[0] for call in backend.calls]
        if unread == "late":
            await asyncio.sleep(0.3)
        ear.gate.set()
        await _over(manual, running)
        assert [call[0] for call in backend.calls].count("record_medication_taken") == records

    asyncio.run(scenario())


def test_a_correction_gpt_live_writes_while_it_closes_stops_the_waiting_record_too(manual, ear, monkeypatch):
    async def scenario():
        backend = Care()
        relay, running = await _start(manual)
        await _pass(manual, relay, 2.0)
        monkeypatch.setattr(config, "LIVE_TOOLS", True)
        relay.tools = ToolRegistry(Link(), backend, monotonic=manual.clock)
        (client,), backend.gate, closing = manual.clients, asyncio.Event(), asyncio.Event()
        client.requested = []
        await _live(manual, _heard("我吃完藥了", 900))
        await _step(manual, relay, live_session.INTENT_WAIT_SECONDS + 0.5)
        close = client.close

        async def slow(wait=2.0):
            await closing.wait()
            client.events_in.put_nowait(_heard("我說錯了，今天還沒吃藥", 1900))
            return await close(wait)

        client.close = slow
        assert await _press(relay) == TAKEN
        backend.gate.set()                                            # the due check answers: the record is next
        await asyncio.sleep(0.05)
        closing.set()
        await _over(manual, running)
        assert [call[0] for call in backend.calls] == ["check_medication_due"]

    asyncio.run(scenario())


def test_the_frame_on_its_way_to_gpt_live_at_the_press_is_read_once(manual, ear, monkeypatch):
    """The sender had taken it out of the queue, and GPT-Live's connection had not taken it yet."""
    given = []

    async def utterances(pcm):
        given.append(pcm)
        return []

    monkeypatch.setattr(side_talk, "utterances", utterances)

    async def scenario():
        relay, running = await _start(manual)
        await _pass(manual, relay, 1.0)
        (client,), stuck = manual.clients, asyncio.Event()

        async def send_audio(pcm):
            await stuck.wait()

        client.send_audio = send_audio
        frame = _pcm(1234, 100)
        manual.robot.inbox.put_nowait(frame)
        await _settle()
        assert not relay._outbound
        assert await _press(relay) == TAKEN
        await _over(manual, running)
        assert given[0].count(frame) == 1 and given[0].endswith(frame)

    asyncio.run(scenario())


def test_a_claim_only_this_server_heard_reaches_family(manual, ear, monkeypatch):
    async def scenario():
        backend = Care()
        relay, running = await _start(manual)
        await _pass(manual, relay, 2.0)
        monkeypatch.setattr(config, "LIVE_TOOLS", True)
        relay.tools = ToolRegistry(Link(), backend, monotonic=manual.clock)
        manual.clients[0].requested = []
        ear.spans = [{"start": 1.0, "end": 1.9, "text": "我吃完药了"}]
        assert await _press(relay) == TAKEN
        await _over(manual, running)
        assert [call[0] for call in backend.calls].count("record_medication_taken") == 1

    asyncio.run(scenario())


def test_a_press_before_the_reminder_was_said_sends_it_by_line(manual, monkeypatch):
    """A check-in task made for a reminder: the robot would have said it after its opening line."""
    rows, marked, lines = {"r-1": {"u_id": 7, "text": "該吃藥了", "language": "zh-TW", "status": "queued_robot"}}, [], []

    async def take(reminder_id):
        return rows.get(reminder_id)

    async def line(reminder_id, u_id, text):
        lines.append((reminder_id, u_id, text))
        return True

    async def mark(reminder_id, status, via, *, conn=None):
        marked.append((reminder_id, status, via))

    async def audio(text, language):
        return _pcm(3000, 1000)

    monkeypatch.setattr(reminders, "take_for_robot", take)
    monkeypatch.setattr(reminders, "_line_if_allowed", line)
    monkeypatch.setattr(reminders, "_mark", mark)
    monkeypatch.setattr(reminders, "audio", audio)
    monkeypatch.setattr(live_session, "_reminder_of", lambda task: {"reminder_id": "r-1", "text": "該吃藥了"})

    async def scenario():
        manual.sleep = lambda seconds: asyncio.sleep(0.01)             # the reminder waits for the opening line
        relay, running = await _start(manual)
        assert relay.medicine_busy() is True                          # the press was refused here
        assert await _press(relay) == TAKEN
        await _over(manual, running)
        await asyncio.gather(*list(live_web_end._background))
        assert lines == [("r-1", 7, "該吃藥了")] and marked == [("r-1", "fired", "line")]

    asyncio.run(scenario())


def test_a_reminder_being_said_is_not_cut_short(manual):
    async def scenario():
        relay, running = await _start(manual)
        assert await relay.speak("該吃藥了", _pcm(3000, 1000))
        assert await _press(relay) == TAKEN
        await _over(manual, running)
        assert manual.robot.json()[1:] == [END_ON_WEB]               # no flush: the robot plays the line out, then rests

    asyncio.run(scenario())


# ── one chat a visit, one owner ─────────────────────────────────────────────────────────────────────────────────────


def test_the_visit_opens_no_other_live_chat_after_a_press(manual):
    """A chat that had dropped starts again by itself (robot app live_again.py): not after End conversation."""
    async def scenario():
        fetchrow = manual.db.fetchrow

        async def ended(query, *args):
            assert "AS ended_on_web" in query and "c.end_reason = 'ended_on_web'" in query
            return {**await fetchrow(query, *args), "ended_on_web": True}

        manual.db.fetchrow = ended
        relay, running = await _start(manual)
        await _over(manual, running)
        assert manual.robot.json() == [END_ON_WEB] and manual.robot.closed == 1000
        assert manual.db.conversations == {} and manual.clients == []

    asyncio.run(scenario())


def test_end_conversation_has_one_owner():
    """Nothing but live_web_end decides what a press does, and the route refuses no running chat (docs/NO-SPAGHETTI.md)."""
    app = Path(live_session.__file__).parents[1]
    sources = {path.name: path.read_text(encoding="utf-8") for path in app.rglob("*.py")}
    assert {name for name, text in sources.items() if "live_web_end.press(" in text} == {"api_reachy.py"}
    assert {name for name, text in sources.items() if "WebEnd(" in text} == {"live_web_end.py"}
    assert {name for name, text in sources.items() if ".record_gate = " in text} == {"tool_registry.py", "live_web_end.py"}
    assert sources["tool_registry.py"].count("await self.record_gate()") == 1   # where every record passes
    for refusal in ('"patient_speaking"', '"chat_ending"', '"medicine_in_progress"'):
        assert refusal not in sources["api_reachy.py"]
    assert "patient_speaking" not in sources["api_reachy.py"]


def test_the_numbers_of_a_press():
    assert (live_web_end.ROBOT_END_SECONDS, live_web_end.HELP_WORDS_SECONDS) == (2.0, live_session.INTENT_WAIT_SECONDS)
    assert live_web_end.SAFETY_SECONDS == conversation.RISK_DEADLINE_SECONDS
    assert live_web_end.REASON == live_session.WEB_END_REASON == "ended_on_web"
    assert "emergency_alert" in tool_registry.FINISH_ON_CLOSE
