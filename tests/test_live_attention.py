"""The attention gate in the live relay (services/attention.py, plan of 15 Nov 2026): in a companion chat with the
patient's switch on, GPT-Live hears only speech meant for 小慈. Side talk starts no stretch, reaches GPT-Live as
silence, and its answers are never played; a name backfills its utterance; a name that was a sound-alike is taken
back; side talk that screens as a risk makes 小慈 step in; the follow-up window, the side pause, the switch read again
during the chat, shadow mode, and the metrics. Driven through the real LiveRelay._open with the companion fakes
(tests/test_live_companion.py), a camera reading the test sets (`look`) and a fake server listener (FakeSide)."""

import asyncio
import logging
import sys
import types

import pytest

_asyncpg_stub = types.ModuleType("asyncpg")
_asyncpg_stub.Pool = object
sys.modules.setdefault("asyncpg", _asyncpg_stub)

from app import config  # noqa: E402
from app.services import attention, live_session  # noqa: E402
from app.services.live_client import LiveEvent  # noqa: E402
from tests.test_live_companion import (DEVICE, HELP_CLIP, PAUSED, START, SAY, CompanionDB, _pcm, _said,  # noqa: E402
                                       _settle, _sound, _speak, _step, _live, _over, cold_start, companion,  # noqa: F401
                                       safe, world)  # noqa: F401
from tests.test_live_relay_chat import _reachy  # noqa: E402
from tests.test_live_tool_backstop import Backend, Link  # noqa: E402
from app.services.tool_registry import ToolRegistry  # noqa: E402

FACING = attention.Look(faces=2, patient=True, yaw=0.02, width=0.20, age=0.2)
TURNED = attention.Look(faces=2, patient=True, yaw=0.50, width=0.20, age=0.2)
SIDEWAYS = attention.Look(faces=2, patient=True, yaw=0.25, width=0.20, age=0.2)
OUT_OF_VIEW = attention.Look(faces=0, patient=False, yaw=None, width=None, age=0.2)
SIDE_RISK = "我媽最近一直說她不想活了"
NOT_PLAYED = "聽得到喔，我在這裡。"


class AttentionDB(CompanionDB):
    """The companion fakes' database, plus the patient's attention switch (`attention`)."""

    attention = True
    wake = True   # the Reachy card's wake call switch (wake.SWITCH_SQL), read by the access re-check while waking

    async def fetchval(self, query, *args):
        if query == live_session.ATTENTION_SQL:
            return self.attention
        if query == live_session.wake.SWITCH_SQL:
            return self.wake
        return await super().fetchval(query, *args)


class FakeSide:
    """The server's listener: what the relay fed it, and the events the test queues for its next poll; `busy`: it is
    still hearing or transcribing an utterance (hearing)."""

    def __init__(self):
        self.fed, self.events, self.closed, self.dropped, self.busy = [], [], False, 0, False

    def feed(self, pcm, now, *, echo, side):
        self.fed.append((now, side, echo))

    def hearing(self, now=None):
        return self.busy or bool(self.events)

    def poll(self):
        events, self.events = self.events, []
        return events

    def close(self):
        self.closed = True


@pytest.fixture
def gated(companion, monkeypatch):
    monkeypatch.setattr(config, "LIVE_PLAY_ALL_REPLIES", False)
    w = companion
    w.db = AttentionDB()
    w.look, w.side, w.switch = FACING, FakeSide(), True
    return w


async def _start(w):
    def seen(u_id):
        w.seen_asked.append(u_id)
        return w.seen

    async def attention_on(u_id):
        return w.switch

    relay = live_session.LiveRelay(w.robot, dict(DEVICE), client_factory=w.factory, clock=w.clock, seen=seen,
                                   sleep=w.sleep, attention_on=attention_on, look=lambda u_id, now: w.look,
                                   listener=lambda: w.side)
    running = asyncio.create_task(relay.run())
    w.robot.inbox.put_nowait(dict(START))
    for _ in range(20):          # _open_attention starts the listener in a thread
        await asyncio.sleep(0.01)
    await _settle()
    return relay, running


async def _mic(w, frames, step=0.1):
    """Microphone frames, the fake clock moving `step` seconds before each (the ring keeps the clock's time)."""
    for frame in frames:
        w.clock.now += step
        w.robot.inbox.put_nowait(frame)
        await _settle()


async def _stretch(w, relay):
    """Facing 小慈, the patient speaks: a stretch starts and runs."""
    w.look = FACING
    await _speak(w)
    await relay._starting
    assert relay._phase == "running"
    return w.clients[-1]


async def _end(w, running):
    w.robot.inbox.put_nowait({"type": "end", "reason": "stopped"})
    await _over(w, running)


def test_the_gate_is_on_with_the_switch_and_off_without_it(gated):
    async def scenario():
        relay, running = await _start(gated)
        assert relay._gate is not None and relay._side is gated.side and not relay._shadow
        await _end(gated, running)
        assert gated.side.closed

        gated.switch = False
        gated.robot.sent.clear()
        relay, running = await _start(gated)
        assert relay._gate is None and relay._side is None
        await _end(gated, running)

    asyncio.run(scenario())


@pytest.mark.parametrize("play_all", [False, True])
def test_side_talk_while_paused_starts_nothing(gated, monkeypatch, play_all):
    monkeypatch.setattr(config, "LIVE_PLAY_ALL_REPLIES", play_all)
    async def scenario():
        gated.look = TURNED
        relay, running = await _start(gated)
        await _mic(gated, [_pcm(800, 100)] * 5)
        await _speak(gated)
        assert gated.clients == [] and relay._phase == "paused"
        assert gated.robot.json()[1:] == []                       # no not_seen either: it was not for 小慈
        assert (relay._gate.state, relay._gate.reason) == (attention.SIDE, "averted")
        assert gated.side.fed and all(side for _, side, _ in gated.side.fed)
        await _end(gated, running)

    asyncio.run(scenario())


def test_play_all_replies_keeps_audio_when_camera_loses_patient_but_filters_background_input(gated, monkeypatch):
    monkeypatch.setattr(config, "LIVE_PLAY_ALL_REPLIES", True)

    async def scenario():
        relay, running = await _start(gated)
        client = await _stretch(gated, relay)
        first, rest = _sound(900), _sound(1200)
        await _live(gated, _said("小慈，請說完"), first)
        await _step(gated, relay, 2)
        assert gated.robot.audio() == [first.data]
        gated.look = OUT_OF_VIEW
        await _speak(gated)
        assert relay._gate.state == attention.SIDE
        await _mic(gated, [_pcm(800, 100)] * 3)
        await _settle()
        assert client.audio[-1] == bytes(len(_pcm(800, 100)))
        await _live(gated, rest)
        await _step(gated, relay, 1)
        assert gated.robot.audio() == [first.data, rest.data]
        assert relay._gate.suppressed == 0
        await _end(gated, running)
    asyncio.run(scenario())


def test_play_all_replies_does_not_withhold_audio_while_a_name_is_being_rechecked(gated, monkeypatch):
    monkeypatch.setattr(config, "LIVE_PLAY_ALL_REPLIES", True)

    async def scenario():
        relay, running = await _start(gated)
        named = await _named_out_of_view(gated, relay)
        gated.side.events.append(_heard(named, "小詞典在哪裡"))
        await _step(gated, relay)
        assert relay._confirming is not None and relay._gate.state == attention.SIDE
        audio = _sound()
        await _live(gated, audio)
        await _step(gated, relay, live_session.HOLD_SECONDS)
        assert gated.robot.audio() == [audio.data]
        await _step(gated, relay, live_session.NAME_SECOND_CONFIRM_SECONDS)
        assert relay._gate.suppressed == 0
        assert not any(message.get("type") == "flush" for message in gated.robot.json())
        await _end(gated, running)
    asyncio.run(scenario())


def test_side_talk_while_paused_sends_nothing_to_the_warm_session(gated, monkeypatch):
    """The warm start (live_session.WARM_START): the next stretch's session is open while paused, but side talk starts
    no stretch, so nothing of it reaches that session; speech meant for 小慈 then takes it over with no connect."""
    async def scenario():
        monkeypatch.setattr(live_session, "WARM_START", True)
        gated.look = TURNED
        relay, running = await _start(gated)
        (client,) = gated.clients                                 # opened while the robot says the opening
        await _mic(gated, [_pcm(800, 100)] * 5)
        await _speak(gated)
        assert (relay._gate.state, relay._gate.reason) == (attention.SIDE, "averted")
        assert relay._phase == "paused" and relay._stretches == 0 and relay._warm.client is client
        assert client.audio == [] and client.commentaries == []
        assert await _stretch(gated, relay) is client and gated.clients == [client]   # no connect
        await _end(gated, running)

    asyncio.run(scenario())


def test_a_stretch_the_gate_starts_hears_only_the_second_before_the_onset(gated):
    async def scenario():
        relay, running = await _start(gated)
        frames = [_pcm(level, 100) for level in range(1, 31)]     # 3 s while paused
        await _mic(gated, frames)
        client = await _stretch(gated, relay)
        lead = int(attention.ONSET_LEAD_SECONDS * 10)
        assert client.audio[-lead:] == frames[-lead:] and len(client.audio) <= lead + 1
        assert frames[-21] not in client.audio                     # the 2 s pre-roll of before: not all of it
        await _end(gated, running)

    asyncio.run(scenario())


def test_side_talk_reaches_gpt_live_as_silence(gated):
    async def scenario():
        relay, running = await _start(gated)
        client = await _stretch(gated, relay)
        gated.look = TURNED
        gated.clock.now += 3
        await _speak(gated)
        frame = _pcm(900, 40)
        await _mic(gated, [frame])
        assert client.audio[-1] == bytes(len(frame))               # silence instead of the side talk
        gated.look = FACING
        await _speak(gated)
        await _mic(gated, [frame])
        assert client.audio[-1] == frame                           # facing 小慈 again: heard
        await _end(gated, running)

    asyncio.run(scenario())


def test_a_name_in_side_talk_sends_that_utterance_to_the_running_stretch(gated):
    async def scenario():
        relay, running = await _start(gated)
        client = await _stretch(gated, relay)
        gated.look = TURNED
        gated.clock.now += 3
        await _speak(gated)
        words = [_pcm(level, 100) for level in range(101, 121)]   # 2 s: GPT-Live hears silence meanwhile
        await _mic(gated, words)
        assert client.audio[-1] == bytes(len(words[-1]))
        gated.side.events.append({"kind": "name", "word": "小慈", "at": gated.clock.now,
                                  "start": gated.clock.now - 1.0})
        await _step(gated, relay)
        await relay._backfill
        assert (relay._gate.state, relay._gate.reason) == (attention.ENGAGED, "name")
        backfilled = client.audio[-13:]                            # from 0.3 s before the utterance's start
        assert backfilled == words[-13:] and relay._gate.backfills == 1 and not relay._backfilling
        await _mic(gated, [_pcm(7, 40)])
        assert client.audio[-1] == _pcm(7, 40)                     # then the live microphone
        await _end(gated, running)

    asyncio.run(scenario())


def test_a_name_at_the_no_words_mark_keeps_its_backfill(gated):
    """Review of 16 Nov 2026: the no-words pause did not wait for a name's backfill. 「小慈，…」 said in side talk just as
    NO_WORDS_PAUSE_SECONDS without the patient's words ran out had its backfill cancelled in the same tick and GPT-Live
    closed before it heard it; the listener's segment was not screened either, since the name had engaged the gate."""
    async def scenario():
        relay, running = await _start(gated)
        client = await _stretch(gated, relay)
        for _ in range(8):                                         # a TV in view: onsets every 5 s, never a word
            await _step(gated, relay, 5.0)
            await _speak(gated)
        gated.look = TURNED
        await _step(gated, relay, 3.0)
        await _speak(gated)                                        # side talk
        words = [_pcm(level, 100) for level in range(101, 122)]   # 2.1 s: GPT-Live hears silence meanwhile
        await _mic(gated, words)
        assert gated.clock.now - relay._stretch_started_at > live_session.NO_WORDS_PAUSE_SECONDS
        assert relay._phase == "running" and client.closes == 0
        gated.side.events.append({"kind": "name", "word": "小慈", "at": gated.clock.now,
                                  "start": gated.clock.now - 1.0})
        await _step(gated, relay)                                  # the name and the no-words check in one tick
        assert relay._phase == "running" and client.closes == 0
        await relay._backfill                                      # not cancelled (it would raise CancelledError)
        assert client.audio[-10:] == words[-10:] and not relay._backfilling
        await _step(gated, relay, 0.1)
        assert relay._phase == "running"
        await _live(gated, _said("小慈，我想喝水"))                   # GPT-Live heard it
        await _step(gated, relay, live_session.TURN_GAP_SECONDS + 0.1)
        assert gated.db.rows("patient") == [("patient", "小慈，我想喝水")] and client.closes == 0
        await _end(gated, running)

    asyncio.run(scenario())


def test_a_name_carries_the_patients_sentence_across_their_pause_out_of_view(gated):
    """Review of 16 Nov 2026: out of view, a name engaged the gate for NAME_RECENT_SECONDS only, so the patient's next
    clause after a pause (「小慈，我剛剛跌倒了，」 then 「現在起不來」) reached GPT-Live as silence."""
    async def scenario():
        relay, running = await _start(gated)
        client = await _stretch(gated, relay)
        gated.look = attention.Look(faces=0, patient=False, yaw=None, width=None, age=0.2)   # they lay down
        gated.clock.now += 3
        await _speak(gated)
        assert (relay._gate.state, relay._gate.reason) == (attention.SIDE, "not_in_view")
        await _mic(gated, [_pcm(300, 100)] * 5)
        named = gated.clock.now
        gated.side.events.append({"kind": "name", "word": "小慈", "at": named, "start": named - 0.5})
        await _step(gated, relay)
        await relay._backfill
        gated.clock.now = named + 2.5
        await _live(gated, _said("小慈，我剛剛跌倒了"))               # GPT-Live heard it: engaged speech goes on
        gated.clock.now = named + 3.5                              # a pause; the name is over 3 s old
        await _speak(gated)                                        # 「現在起不來」
        assert (relay._gate.state, relay._gate.reason) == (attention.ENGAGED, "name_sticky")
        frame = _pcm(900, 40)
        await _mic(gated, [frame])
        assert client.audio[-1] == frame                           # heard, not silence
        await _end(gated, running)

    asyncio.run(scenario())


def test_a_name_in_side_talk_while_paused_starts_a_stretch_with_that_utterance(gated):
    async def scenario():
        gated.look = TURNED
        relay, running = await _start(gated)
        words = [_pcm(level, 100) for level in range(1, 31)]
        await _mic(gated, words)
        await _speak(gated)
        assert gated.clients == []
        gated.side.events.append({"kind": "name", "word": "日希", "at": gated.clock.now,
                                  "start": gated.clock.now - 2.0})
        await _step(gated, relay)
        await relay._starting
        (client,) = gated.clients
        assert client.audio == words[-23:]                         # the utterance from 0.3 s before its start
        await _end(gated, running)

    asyncio.run(scenario())


def test_a_name_that_was_a_sound_alike_is_taken_back_and_its_answer_never_played(gated):
    async def scenario():
        relay, running = await _start(gated)
        await _stretch(gated, relay)
        gated.look = TURNED
        gated.clock.now += 3
        await _speak(gated)
        await _mic(gated, [_pcm(300, 100)] * 10)
        now = gated.clock.now
        gated.side.events.append({"kind": "name", "word": "小慈", "at": now, "start": now - 1.0})
        await _step(gated, relay)
        await relay._backfill
        assert relay._gate.state == attention.ENGAGED
        gated.side.events.append({"kind": "segment", "start": now - 1.0, "end": now + 0.2, "side": True,
                                  "text": "小词典在哪里？", "lang": "zh", "emotion": "NEUTRAL", "event": "Speech", "ms": 60})
        await _step(gated, relay)
        # GPT-Live heard the named utterance: it hears silence now, and its transcript may still confirm the name
        assert relay._gate.state == attention.SIDE and relay._confirming is not None
        before = len(gated.robot.audio())
        await _live(gated, _sound())                               # GPT-Live answers what it heard: held
        await _step(gated, relay, 1.0)
        assert len(gated.robot.audio()) == before and relay._gate.false_names == 0
        await _step(gated, relay, live_session.NAME_SECOND_CONFIRM_SECONDS)
        assert len(gated.robot.audio()) == before and relay._confirming is None
        assert (relay._gate.state, relay._gate.false_names, relay._gate.suppressed) == (attention.SIDE, 1, 1)
        await _end(gated, running)

    asyncio.run(scenario())


# ── GPT-Live as the name's second confirm (chat 15aeec05, 16 Nov 2026) ──

async def _named_out_of_view(w, relay):
    """Chat 15aeec05: out of view, but 6.7 s after the camera verified the patient (w.seen), they say 小慈 and more
    (3 s of microphone while paused, side talk not_in_view); the spotter's hit starts GPT-Live at once, camera first,
    from 0.3 s before the utterance's start (2.3 s of kept audio). Returns the name's time."""
    w.look = OUT_OF_VIEW
    await _mic(w, [_pcm(level, 100) for level in range(1, 31)])
    await _speak(w)
    assert (relay._gate.state, relay._gate.reason) == (attention.SIDE, "not_in_view")
    named = w.clock.now
    w.side.events.append({"kind": "name", "word": "小慈", "at": named, "start": named - 2.0})
    await _step(w, relay)
    await relay._starting
    assert len(w.clients) == 1 and relay._phase == "running"
    return named


def _heard(named, text):
    """SenseVoice's segment of the named utterance (from 2 s before the name to 0.5 s after)."""
    return {"kind": "segment", "start": named - 2.0, "end": named + 0.5, "side": True, "text": text, "lang": "zh",
            "emotion": "NEUTRAL", "event": "Speech", "ms": 70}


def _gpt_heard(text, start_ms=300, end_ms=2300):
    """GPT-Live's transcript of the named utterance, timed in its session's input audio: the stretch's kept audio
    begins 0.3 s before the utterance."""
    return LiveEvent(type="input_text", text=text, start_ms=start_ms, end_ms=end_ms)


def test_gpt_lives_transcript_confirms_a_name_sensevoice_wrote_otherwise_and_its_reply_plays(gated, caplog):
    """Chat 15aeec05 (16 Nov 2026, 22:55:47-22:56:07): 「小慈你會聽到我的聲音嗎」 said out of view started GPT-Live at once
    (camera first); SenseVoice wrote no name form, the gate went back to side talk, and GPT-Live's right answer was
    dropped and stored as if 小慈 had said it. GPT-Live's own transcript had 小慈 at the start: it confirms the name
    (SenseVoice's 小树, a call no sound rule can take, 17 Nov 2026)."""
    async def scenario():
        relay, running = await _start(gated)
        named = await _named_out_of_view(gated, relay)
        await _live(gated, _gpt_heard("小慈你會聽到我的聲音嗎"))
        gated.side.events.append(_heard(named, "小树你会听到我的声音吗"))
        await _step(gated, relay)
        assert (relay._gate.state, relay._gate.reason) == (attention.ENGAGED, "name")
        assert relay._confirming is None and relay._gate.false_names == 0
        await _live(gated, _reachy(NOT_PLAYED), _sound(), _sound())
        await _step(gated, relay, live_session.HOLD_SECONDS)
        assert gated.robot.audio() and relay._gate.suppressed == 0     # 小慈 answers
        await _end(gated, running)
        (reply,) = [turn for turn in gated.db.turns if turn["text"] == NOT_PLAYED]
        assert "suppressed" not in reply["metrics"]["live"]

    with caplog.at_level(logging.INFO):
        asyncio.run(scenario())
    assert "the name confirmed by gpt_live (小慈)" in caplog.text
    assert "听到" not in caplog.text and "聽到" not in caplog.text    # never the words


def test_a_reply_held_after_sensevoices_rejection_plays_once_gpt_lives_transcript_confirms_the_name(gated):
    async def scenario():
        relay, running = await _start(gated)
        named = await _named_out_of_view(gated, relay)
        client = gated.clients[-1]
        gated.side.events.append(_heard(named, "小子你会听到我的声音吗"))
        await _step(gated, relay)
        assert relay._gate.state == attention.SIDE and relay._confirming is not None
        frame = _pcm(900, 40)
        await _mic(gated, [frame])
        assert client.audio[-1] == bytes(len(frame))                # GPT-Live hears silence from the rejection on
        await _live(gated, _sound(), _sound())                      # its reply starts: held
        await _step(gated, relay, live_session.HOLD_SECONDS)
        assert gated.robot.audio() == []
        await _live(gated, _gpt_heard("小慈，你會聽到我的聲音嗎"))     # its transcript comes in time
        assert (relay._gate.state, relay._gate.reason) == (attention.ENGAGED, "name")
        assert gated.robot.audio()                                   # the held reply plays
        assert relay._gate.false_names == 0 and relay._gate.suppressed == 0
        await _mic(gated, [frame])
        assert client.audio[-1] == frame                             # and GPT-Live hears the patient again
        await _end(gated, running)

    asyncio.run(scenario())


def test_without_a_call_in_gpt_lives_transcript_the_held_reply_is_dropped_and_stored_as_not_played(gated, caplog):
    async def scenario():
        relay, running = await _start_with(gated, ["footing"])
        named = await _named_out_of_view(gated, relay)
        await _live(gated, _gpt_heard("我在看小慈的照片"))           # a name, but not in call position
        gated.side.events.append(_heard(named, "小次的照片在这里"))
        await _step(gated, relay)
        assert relay._confirming is not None
        await _live(gated, _reachy(NOT_PLAYED), _sound())
        await _step(gated, relay, 1.0)
        assert gated.robot.audio() == [] and relay._gate.false_names == 0
        await _step(gated, relay, live_session.NAME_SECOND_CONFIRM_SECONDS)
        assert relay._confirming is None and gated.robot.audio() == []
        assert gated.robot.json("footing") == []                     # the bystander posture waited for the decision
        assert (relay._gate.state, relay._gate.false_names, relay._gate.suppressed) == (attention.SIDE, 1, 1)
        await _step(gated, relay, 1.0)
        assert gated.robot.json("footing")[-1]["state"] == "side"
        await _end(gated, running)
        (reply,) = [turn for turn in gated.db.turns if turn["text"] == NOT_PLAYED]
        assert reply["metrics"]["live"]["suppressed"] is True

    with caplog.at_level(logging.INFO):
        asyncio.run(scenario())
    assert "the name was a sound-alike (GPT-Live's transcript did not confirm it either)" in caplog.text
    assert "SenseVoice wrote 小次 where a name would be" in caplog.text
    assert "照片" not in caplog.text and "这里" not in caplog.text    # two characters, never the rest of the words


def test_only_gpt_lives_fragments_of_the_named_utterance_confirm_it(gated):
    async def scenario():
        relay, running = await _start(gated)
        named = await _named_out_of_view(gated, relay)
        # GPT-Live's transcript of the named utterance has no name; a call 6 s later in its input is another one
        await _live(gated, _gpt_heard("你會聽到我的聲音嗎"), _gpt_heard("小慈，", start_ms=8300, end_ms=8800))
        gated.side.events.append(_heard(named, "小树你会听到我的声音吗"))
        await _step(gated, relay)
        assert relay._confirming is not None
        await _step(gated, relay, live_session.NAME_SECOND_CONFIRM_SECONDS)
        assert (relay._gate.state, relay._gate.false_names) == (attention.SIDE, 1)
        await _end(gated, running)

    asyncio.run(scenario())


def test_the_users_own_call_confirms_by_its_sound_only_a_name_the_spotter_heard(gated, caplog):
    """17 Nov 2026: SenseVoice wrote the user's 小慈 as 小次, 小池, 小吃... (her 10 real calls); after the spotter's 小慈
    the call's sound confirms it, while the same words with no spotter's hit stay side talk (the strict list)."""
    async def scenario():
        relay, running = await _start(gated)
        named = await _named_out_of_view(gated, relay)
        gated.side.events.append(_heard(named, "小次，你听到我的声音吗？"))
        await _step(gated, relay)
        assert (relay._gate.state, relay._gate.reason, relay._confirming) == (attention.ENGAGED, "name", None)
        assert relay._gate.false_names == 0
        await _step(gated, relay, 3.0)
        await _speak(gated)                                          # later, out of view: side talk again
        assert relay._gate.state == attention.SIDE
        now = gated.clock.now
        gated.side.events.append({"kind": "segment", "start": now - 1.0, "end": now, "side": True,
                                  "text": "小吃，你在吗", "lang": "zh", "emotion": "NEUTRAL", "event": "Speech", "ms": 60})
        await _step(gated, relay)
        assert relay._gate.state == attention.SIDE                   # without the spotter's hit: the strict list
        await _end(gated, running)

    with caplog.at_level(logging.INFO):
        asyncio.run(scenario())
    assert "the name confirmed by sensevoice (小次, by sound)" in caplog.text
    assert "a name the spotter missed" not in caplog.text


def test_after_a_hit_on_another_word_a_call_that_sounds_like_xiaoci_is_a_sound_alike(gated):
    async def scenario():
        relay, running = await _start(gated)
        gated.look = OUT_OF_VIEW
        await _mic(gated, [_pcm(level, 100) for level in range(1, 31)])
        await _speak(gated)
        named = gated.clock.now
        gated.side.events.append({"kind": "name", "word": "Reachy", "at": named, "start": named - 2.0})
        await _step(gated, relay)
        await relay._starting
        gated.side.events.append(_heard(named, "小吃。"))
        await _step(gated, relay)
        await _step(gated, relay, live_session.NAME_SECOND_CONFIRM_SECONDS)
        assert (relay._gate.state, relay._gate.false_names) == (attention.SIDE, 1)
        await _end(gated, running)

    asyncio.run(scenario())


def test_gpt_lives_transcript_confirms_the_users_call_by_its_sound_too(gated, caplog):
    """GPT-Live wrote the user's 小慈 as 小刺 (16 Nov 2026): after the spotter's 小慈, its sound is a call there too."""
    async def scenario():
        relay, running = await _start(gated)
        named = await _named_out_of_view(gated, relay)
        await _live(gated, _gpt_heard("小刺，你會聽到我的聲音嗎"))
        gated.side.events.append(_heard(named, "九次你会听到我的声音吗"))
        await _step(gated, relay)
        assert (relay._gate.state, relay._gate.reason) == (attention.ENGAGED, "name")
        assert relay._confirming is None and relay._gate.false_names == 0
        await _end(gated, running)

    with caplog.at_level(logging.INFO):
        asyncio.run(scenario())
    assert "the name confirmed by gpt_live (小刺, by sound)" in caplog.text


def test_the_names_candidate_and_its_confirmations_are_logged_only_in_the_live_voice_test(gated, monkeypatch, caplog):
    async def scenario():
        relay, running = await _start(gated)
        named = await _named_out_of_view(gated, relay)
        monkeypatch.setattr(config, "LIVE_VOICE_TEST", False)
        gated.side.events.append(_heard(named, "小慈，你听得到吗"))
        await _step(gated, relay)
        assert relay._gate.state == attention.ENGAGED                # confirmed by SenseVoice, not logged
        await _step(gated, relay, 4.0)
        again = gated.clock.now
        gated.side.events.append({"kind": "name", "word": "小慈", "at": again, "start": again - 1.0})
        await _step(gated, relay)
        gated.side.events.append({"kind": "segment", "start": again - 1.0, "end": again + 0.3, "side": False,
                                  "text": "小次在吗", "lang": "zh", "emotion": "NEUTRAL", "event": "Speech", "ms": 60})
        await _step(gated, relay)
        await _step(gated, relay, live_session.NAME_SECOND_CONFIRM_SECONDS)
        assert relay._gate.false_names == 1
        await _end(gated, running)

    with caplog.at_level(logging.INFO):
        asyncio.run(scenario())
    assert "the name was a sound-alike" in caplog.text
    assert "where a name would be" not in caplog.text and "小次" not in caplog.text
    assert "the name confirmed by" not in caplog.text


def test_a_reply_never_played_stays_out_of_the_next_stretchs_history(gated):
    async def scenario():
        relay, running = await _start(gated)
        named = await _named_out_of_view(gated, relay)
        await _live(gated, _gpt_heard("你會聽到我的聲音嗎"))
        gated.side.events.append(_heard(named, "小树你会听到我的声音吗"))
        await _step(gated, relay)
        await _live(gated, _reachy(NOT_PLAYED), _sound())
        await _step(gated, relay, live_session.NAME_SECOND_CONFIRM_SECONDS)
        assert relay._gate.suppressed == 1
        await _step(gated, relay, live_session.QUIET_PAUSE_SECONDS)  # quiet this long pauses GPT-Live
        assert relay._phase == "paused"
        (stored,) = [turn for turn in gated.db.turns if turn["text"] == NOT_PLAYED]
        assert stored["metrics"]["live"]["suppressed"] is True
        gated.look = FACING
        await _speak(gated)
        await relay._starting
        instructions = gated.clients[-1].args[3]
        assert '"text": "你會聽到我的聲音嗎"' in instructions          # the history is there ...
        assert NOT_PLAYED not in instructions                        # ... but never the reply 小慈 did not say
        await _end(gated, running)

    asyncio.run(scenario())


# ── A reply never played is stored on its own (review of 17 Nov 2026) ──

PLAYED = "今天天氣很好，要不要出去走走？"
NEVER = "小詞典在書架上。"


def _suppressed(w, text):
    """Whether the stored Reachy turn that holds `text` is marked as not played (None: no mark)."""
    (turn,) = [turn for turn in w.db.turns if turn["role"] == "reachy" and text in turn["text"]]
    return ((turn["metrics"] or {}).get("live") or {}).get("suppressed")


def test_a_reply_that_played_is_stored_apart_from_a_held_reply_never_played_after_it(gated):
    """Reachy's open group held a reply the robot played and, after it, GPT-Live's answer to a sound-alike name (held,
    then dropped) whose input transcript came late: stored whole as not played, the played reply left 小慈's history
    and the summary's input."""
    async def scenario():
        relay, running = await _start(gated)
        await _stretch(gated, relay)
        await _live(gated, _said("今天天氣怎麼樣"))
        await _live(gated, _reachy(PLAYED), _sound(), _sound())
        await _step(gated, relay, 1.0)
        await _step(gated, relay, 2.0)
        assert gated.robot.audio()                                   # played
        gated.look = TURNED
        gated.clock.now += 3
        await _speak(gated)
        await _mic(gated, [_pcm(300, 100)] * 10)
        now = gated.clock.now
        gated.side.events.append({"kind": "name", "word": "小慈", "at": now, "start": now - 1.0})
        await _step(gated, relay)
        await relay._backfill
        gated.side.events.append({"kind": "segment", "start": now - 1.0, "end": now + 0.2, "side": True,
                                  "text": "小词典在哪里？", "lang": "zh", "emotion": "NEUTRAL", "event": "Speech", "ms": 60})
        await _step(gated, relay)
        assert relay._confirming is not None
        await _live(gated, _reachy(NEVER), _sound())                # its answer, before its transcript of the words
        await _step(gated, relay, 1.0)
        await _step(gated, relay, live_session.NAME_SECOND_CONFIRM_SECONDS)
        assert relay._gate.suppressed == 1
        await _live(gated, _said("小詞典在哪裡"))                    # the transcript, late
        await _step(gated, relay, 2.0)
        await _end(gated, running)
        assert (_suppressed(gated, PLAYED), _suppressed(gated, NEVER)) == (None, True)
        assert not [turn for turn in gated.db.turns if PLAYED in turn["text"] and NEVER in turn["text"]]

    asyncio.run(scenario())


def test_a_held_reply_whose_words_came_before_gpt_lives_transcript_is_still_stored_as_not_played(gated):
    """GPT-Live's transcript of the named utterance came within the second confirm's window but after its held reply's
    words: the patient's new turn closed Reachy's group before the confirm decided, so the reply was stored as
    played."""
    async def scenario():
        relay, running = await _start(gated)
        named = await _named_out_of_view(gated, relay)
        gated.side.events.append(_heard(named, "小树你会听到我的声音吗"))
        await _step(gated, relay)
        assert relay._confirming is not None
        await _live(gated, _reachy(NOT_PLAYED), _sound())            # its answer first ...
        await _live(gated, _gpt_heard("你會聽到我的聲音嗎"))          # ... then its transcript, with no call in it
        await _step(gated, relay, live_session.NAME_SECOND_CONFIRM_SECONDS)
        assert relay._gate.suppressed == 1 and gated.robot.audio() == []
        await _end(gated, running)
        assert _suppressed(gated, NOT_PLAYED) is True
        assert [turn["text"] for turn in gated.db.turns if turn["role"] == "patient"] == ["你會聽到我的聲音嗎"]

    asyncio.run(scenario())


def test_the_mark_of_a_wordless_reply_never_played_never_carries_to_the_next_reply_that_plays(gated):
    """GPT-Live made a sound with no words during side talk (never played); the patient turned back and spoke while
    that sound was still open, so its mark stayed and the next reply, which played, was stored as not played."""
    async def scenario():
        relay, running = await _start(gated)
        await _stretch(gated, relay)
        await _live(gated, _said("你好"), _sound())
        await _step(gated, relay, live_session.HOLD_SECONDS)
        await _step(gated, relay, 2.0)
        gated.look = TURNED
        await _speak(gated)
        await _live(gated, _sound())                                  # speaks up during side talk: never played
        assert relay._gate.suppressed == 1
        gated.look = FACING
        await _speak(gated)
        await _live(gated, _said("明天會下雨嗎"))                      # while that sound is still open
        await _step(gated, relay, 2.0)
        before = len(gated.robot.audio())
        await _live(gated, _reachy(PLAYED), _sound(), _sound())
        await _step(gated, relay, live_session.HOLD_SECONDS)
        assert len(gated.robot.audio()) > before                     # played
        await _step(gated, relay, 2.0)
        await _live(gated, _said("謝謝"))
        await _step(gated, relay, 2.0)
        await _end(gated, running)
        assert _suppressed(gated, PLAYED) is None

    asyncio.run(scenario())


def test_risk_words_said_while_gpt_live_heard_silence_are_screened_after_its_transcript_confirms_the_name(gated):
    """GPT-Live's transcript confirmed the name and engaged the gate again before SenseVoice's segment of the words
    said meanwhile (heard by GPT-Live as silence) arrived; the side screen skipped it as no side talk any more, so no
    layer screened 「我不想活了」."""
    async def scenario():
        relay, running = await _start(gated)
        named = await _named_out_of_view(gated, relay)
        client = gated.clients[-1]
        gated.side.events.append(_heard(named, "小树你会听到我的声音吗"))
        await _step(gated, relay)
        assert relay._gate.state == attention.SIDE and relay._confirming is not None
        await _mic(gated, [_pcm(900, 100)] * 15)                     # they go on: GPT-Live hears silence
        assert all(chunk == bytes(len(chunk)) for chunk in client.audio[-15:])
        await _live(gated, _gpt_heard("小慈，你會聽到我的聲音嗎"))    # confirmed, 1.5 s after the rejection
        assert relay._gate.state == attention.ENGAGED
        now = gated.clock.now
        gated.side.events.append({"kind": "segment", "start": now - 1.5, "end": now, "side": True, "text": "我不想活了",
                                  "lang": "zh", "emotion": "NEUTRAL", "event": "Speech", "ms": 70})
        await _step(gated, relay)
        await _over(gated, running)
        assert {**SAY, "clip": HELP_CLIP} in gated.robot.json()
        assert gated.robot.json()[-1] == {"type": "end", "reason": "risk", "risk": True}
        assert len(gated.alerts) == 1 and gated.db.chat()["end_reason"] == "risk"

    asyncio.run(scenario())


def test_side_talk_after_a_name_rejected_while_gpt_live_starts_reaches_it_only_as_silence(gated):
    """A name SenseVoice rejected while GPT-Live was still starting (5-6 s on a phone hotspot): what the microphone
    heard after the rejection was kept as heard and sent to OpenAI with the kept audio once GPT-Live started."""
    async def scenario():
        relay, running = await _start(gated)
        gated.look = OUT_OF_VIEW
        await _mic(gated, [_pcm(level, 100) for level in range(1, 31)])
        await _speak(gated)
        gated.start_gate = asyncio.Event()                           # GPT-Live is slow to start
        named = gated.clock.now
        gated.side.events.append({"kind": "name", "word": "小慈", "at": named, "start": named - 2.0})
        await _step(gated, relay)
        assert relay._phase == "starting" and relay._gate.state == attention.ENGAGED
        gated.side.events.append(_heard(named, "小树你会听到我的声音吗"))
        await _step(gated, relay)
        assert relay._gate.state == attention.SIDE and relay._confirming is not None
        side = _pcm(777, 100)
        await _mic(gated, [side] * 20)                               # 2 s of side talk after the rejection
        gated.start_gate.set()
        await relay._starting
        client = gated.clients[-1]
        assert side not in client.audio
        assert sum(chunk == bytes(len(side)) for chunk in client.audio) >= 20   # kept as silence, in its place
        assert _pcm(30, 100) in client.audio                         # the named utterance itself goes as heard
        await _end(gated, running)

    asyncio.run(scenario())


def test_side_talk_that_screens_as_a_risk_makes_xiaoci_step_in(gated, caplog):
    async def scenario():
        gated.look = TURNED
        relay, running = await _start(gated)
        await _speak(gated)
        now = gated.clock.now
        gated.side.events.append({"kind": "segment", "start": now - 2.0, "end": now, "side": True,
                                  "text": SIDE_RISK, "lang": "zh", "emotion": "NEUTRAL", "event": "Speech", "ms": 90})
        await _step(gated, relay)
        await _over(gated, running)
        assert {**SAY, "clip": HELP_CLIP} in gated.robot.json()
        assert gated.robot.json()[-1] == {"type": "end", "reason": "risk", "risk": True}
        (side_turn,) = [turn for turn in gated.db.turns if turn["text"] == SIDE_RISK]
        assert side_turn["flagged"] and side_turn["metrics"]["live"] == {"side_talk": True}
        (alert,) = gated.alerts
        assert "不確定是誰說的" in str(alert) and SIDE_RISK in str(alert)
        assert gated.db.chat()["end_reason"] == "risk"

    with caplog.at_level(logging.INFO):
        asyncio.run(scenario())
    assert SIDE_RISK not in caplog.text                            # the words are never logged


def test_a_named_risk_while_paused_and_out_of_view_is_still_screened(gated, caplog):
    """16 Nov 2026 review: a name from a patient out of view engages the gate, but a paused relay starts GPT-Live
    camera first, so it stays paused and GPT-Live never hears the words; the listener's segment (not side talk any
    more, the gate being engaged) is then the only place they can be screened."""
    async def scenario():
        gated.seen = False
        relay, running = await _start(gated)
        assert relay._phase == "paused"
        now = gated.clock.now
        relay._gate.move(now, attention.ENGAGED, "name")              # what _engage_by_name does first
        gated.side.events.append({"kind": "segment", "start": now - 2.0, "end": now, "side": False,
                                  "text": "小慈，" + SIDE_RISK, "lang": "zh", "emotion": "NEUTRAL", "event": "Speech",
                                  "ms": 90})
        await _step(gated, relay)
        await _over(gated, running)
        assert {**SAY, "clip": HELP_CLIP} in gated.robot.json()
        assert gated.robot.json()[-1] == {"type": "end", "reason": "risk", "risk": True}
        assert len(gated.alerts) == 1 and gated.db.chat()["end_reason"] == "risk"
        assert gated.clients == []                                  # GPT-Live never started

    with caplog.at_level(logging.INFO):
        asyncio.run(scenario())
    assert SIDE_RISK not in caplog.text


def test_the_cards_end_conversation_waits_until_the_servers_listener_has_screened_side_talk(gated):
    """Side talk reaches GPT-Live as silence: only the server's listener screens it, once its segment comes
    (_on_side_segment). So the card's End conversation waits (patient_speaking: 409 patient_speaking) from the robot's
    speech signal, side talk too, while the listener still hears or transcribes it, and until its segment was polled; a
    risk in it then still makes 小慈 step in. Side talk is still no patient speech for the quiet pause."""
    async def scenario():
        gated.look = TURNED
        relay, running = await _start(gated)
        quiet_since = relay._last_patient_at
        await _speak(gated)                                        # side talk: starts nothing
        assert relay._phase == "paused" and relay._last_patient_at == quiet_since
        assert relay.patient_speaking() is True                    # the listener may not have heard it start yet
        gated.side.busy = True                                     # it hears the utterance, then transcribes it
        gated.clock.now += live_session.WEB_END_SPEECH_GAP_SECONDS + 5.0
        assert relay.patient_speaking() is True
        gated.side.busy = False
        now = gated.clock.now
        gated.side.events.append({"kind": "segment", "start": now - 7.0, "end": now, "side": True,
                                  "text": SIDE_RISK, "lang": "zh", "emotion": "NEUTRAL", "event": "Speech", "ms": 90})
        assert relay.patient_speaking() is True and relay.outcome is None   # its segment waits for the next tick
        await _step(gated, relay)                                  # screened: a risk, 小慈 steps in
        await _over(gated, running)
        assert gated.db.chat()["end_reason"] == "risk" and len(gated.alerts) == 1

    asyncio.run(scenario())


def test_talk_that_never_pauses_holds_the_cards_end_conversation_at_most_its_limit(gated):
    """A TV or family chatting near the robot: the listener hears on and on. The press waits at most
    WEB_END_TALK_MAX_SECONDS from the first press it held, then ends the chat as the card asked; a press long after
    the last held one counts afresh."""
    async def scenario():
        gated.look = TURNED
        relay, running = await _start(gated)
        gated.side.busy = True                                     # the TV goes on and on
        assert relay.patient_speaking() is True                    # the first press it holds
        gated.clock.now += live_session.WEB_END_TALK_MAX_SECONDS - 0.1
        assert relay.patient_speaking() is True
        gated.clock.now += live_session.WEB_END_RETRY_SECONDS + 1.0   # nobody pressed for a while: counts afresh
        assert relay.patient_speaking() is True
        held = []
        for _ in range(4):                                         # pressed again every 5 s
            gated.clock.now += 5.0
            held.append(relay.patient_speaking())
        assert held == [True, True, True, False]                   # 20 s after this try's first press
        assert relay.medicine_busy() is False and relay.end_on_web() is True
        await _over(gated, running)
        assert gated.db.chat()["end_reason"] == live_session.WEB_END_REASON and gated.alerts == []

    asyncio.run(scenario())


def test_side_talk_with_no_risk_and_no_name_changes_nothing(gated):
    async def scenario():
        gated.look = TURNED
        relay, running = await _start(gated)
        await _speak(gated)
        now = gated.clock.now
        gated.side.events.append({"kind": "segment", "start": now - 2.0, "end": now, "side": True,
                                  "text": "我們等一下去吃飯", "lang": "zh", "emotion": "HAPPY", "event": "Speech", "ms": 70})
        await _step(gated, relay)
        assert relay.outcome is None and gated.clients == [] and relay._gate.state == attention.SIDE
        assert [turn["text"] for turn in gated.db.turns if turn["role"] == "patient"] == []   # nothing stored
        await _end(gated, running)

    asyncio.run(scenario())


def test_speech_with_the_patient_out_of_view_starts_nothing_even_right_after_xiaoci_spoke(gated):
    """16 Nov 2026 (chat ea985c1f): bystanders off camera were engaged by sticky and follow-up with faces 0, and
    GPT-Live answered them; every answer opened the next follow-up window."""
    async def scenario():
        gated.look = attention.Look(faces=0, patient=False, yaw=None, width=None, age=0.2)
        relay, running = await _start(gated)
        gated.robot.inbox.put_nowait({"type": "playing"})
        gated.robot.inbox.put_nowait({"type": "idle"})             # the opening is over: the follow-up window
        await _settle()
        gated.clock.now += 2
        await _speak(gated)
        assert gated.clients == [] and (relay._gate.state, relay._gate.reason) == (attention.SIDE, "not_in_view")
        assert gated.robot.json()[1:] == []                       # side talk: no not_seen either
        gated.look = None                                          # no camera reading at all
        await _speak(gated)
        assert gated.clients == [] and relay._gate.reason == "not_in_view"
        await _end(gated, running)

    asyncio.run(scenario())


def test_the_mouth_check_in_shadow_logs_what_it_would_decide_and_changes_nothing(gated, monkeypatch, caplog):
    monkeypatch.setattr(config, "LIVE_MOUTH_GATE", "shadow")

    async def scenario():
        gated.look = FACING._replace(mouth=0.01)                  # facing 小慈, lips still: someone else talks
        relay, running = await _start(gated)
        await _speak(gated)
        await relay._starting                                     # engaged by the look, as before
        assert len(gated.clients) == 1 and relay._gate.reason == "look"
        await _live(gated, _said("今天天氣很好"))
        await _step(gated, relay, live_session.TURN_GAP_SECONDS + 0.1)
        (turn,) = [turn for turn in gated.db.turns if turn["role"] == "patient"]
        assert turn["metrics"]["gate"]["mouth"] == 0.01 and turn["metrics"]["gate"]["mouth_would"] == "still_mouth"
        await _end(gated, running)

    with caplog.at_level(logging.INFO):
        asyncio.run(scenario())
    assert ("attention engaged (look; faces 2, yaw 0.02, width 0.2, mouth 0.01, would be side: still_mouth"
            in caplog.text)


def test_the_mouth_check_on_makes_a_patient_whose_lips_stayed_still_side_talk(gated, monkeypatch):
    monkeypatch.setattr(config, "LIVE_MOUTH_GATE", "on")

    async def scenario():
        gated.look = FACING._replace(mouth=0.01)
        relay, running = await _start(gated)
        await _speak(gated)
        assert gated.clients == [] and relay._gate.reason == "still_mouth"
        gated.look = FACING._replace(mouth=0.2)                   # their lips move: they speak
        await _speak(gated)
        await relay._starting
        assert len(gated.clients) == 1 and relay._gate.reason == "look"
        await _end(gated, running)

    asyncio.run(scenario())


def test_the_energy_check_in_shadow_logs_a_quiet_onset_and_changes_nothing(gated, monkeypatch, caplog):
    monkeypatch.setattr(config, "LIVE_ENERGY_GATE", "shadow")

    async def scenario():
        relay, running = await _start(gated)
        relay.voice = None                                         # the detector only, no reading
        await _mic(gated, [_pcm(40, 100)] * 10)                    # the room, never louder than its floor
        await _speak(gated)
        await relay._starting                                      # the onset still starts a stretch
        assert len(gated.clients) == 1
        await _live(gated, _said("今天天氣很好"))
        await _step(gated, relay, live_session.TURN_GAP_SECONDS + 0.1)
        (turn,) = [turn for turn in gated.db.turns if turn["role"] == "patient"]
        assert turn["metrics"]["gate"]["loud"] is False and turn["metrics"]["gate"]["floor"] == 40
        await _end(gated, running)

    with caplog.at_level(logging.INFO):
        asyncio.run(scenario())
    assert "loud False, floor 40" in caplog.text


def test_the_energy_check_on_makes_an_onset_without_a_loud_window_side_talk(gated, monkeypatch):
    monkeypatch.setattr(config, "LIVE_ENERGY_GATE", "on")

    async def scenario():
        relay, running = await _start(gated)
        relay.voice = None
        await _mic(gated, [_pcm(40, 100)] * 10)
        await _speak(gated)                                        # a sound the robot took for speech, faint
        assert gated.clients == [] and relay._gate.reason == "below_floor"
        assert relay._gate.counts["below_floor"] == 1
        await _mic(gated, [_pcm(40, 100)] * 10 + [_pcm(2000, 100)] * 3)   # a voice over the floor
        await _speak(gated)
        await relay._starting
        assert len(gated.clients) == 1 and relay._gate.reason == "look"
        await _end(gated, running)

    asyncio.run(scenario())


def test_the_follow_up_window_answers_without_name_or_look_then_closes(gated):
    async def scenario():
        gated.look = SIDEWAYS                                      # someone else there, the patient not facing
        relay, running = await _start(gated)
        gated.robot.inbox.put_nowait({"type": "playing"})
        gated.robot.inbox.put_nowait({"type": "idle"})             # the opening (a question) is over
        await _settle()
        gated.clock.now += live_session.attention.FOLLOW_UP_QUESTION_SECONDS + 1
        await _speak(gated)
        assert gated.clients == [] and relay._gate.reason == "others"
        gated.robot.inbox.put_nowait({"type": "idle"})             # 小慈 spoke again
        await _settle()
        gated.clock.now += 5
        await _speak(gated)
        await relay._starting
        assert len(gated.clients) == 1 and relay._gate.reason == "followup"
        await _end(gated, running)

    asyncio.run(scenario())


def test_a_long_stretch_of_side_talk_pauses_gpt_live(gated):
    async def scenario():
        relay, running = await _start(gated)
        await _stretch(gated, relay)
        await _live(gated, _said("你好"), _sound())                # the patient spoke, GPT-Live answered
        await _step(gated, relay, 1.0)
        await _step(gated, relay, 2.0)                             # its sound and the patient's turn are over
        gated.look = TURNED
        await _speak(gated)
        await _step(gated, relay, attention.SIDE_PAUSE_SECONDS - 1)
        assert relay._phase == "running"
        await _step(gated, relay, 2)
        assert relay._phase == "paused" and PAUSED in gated.robot.json()
        await _end(gated, running)

    asyncio.run(scenario())


def test_gpt_live_speaking_up_during_side_talk_is_never_played(gated):
    async def scenario():
        relay, running = await _start(gated)
        await _stretch(gated, relay)
        await _live(gated, _said("你好"), _sound())
        await _step(gated, relay, 1.0)
        await _step(gated, relay, 2.0)
        heard = len(gated.robot.audio())
        assert heard > 0                                           # its answer to the patient was played
        gated.look = TURNED
        await _speak(gated)
        await _live(gated, _sound())                               # nobody asked it anything
        await _step(gated, relay, 1.0)
        assert len(gated.robot.audio()) == heard and relay._gate.suppressed == 1
        await _end(gated, running)

    asyncio.run(scenario())


async def _lookup_running(w, relay):
    """The patient asked, GPT-Live answered (「好，我來看看喔。」) and asked for get_weather, which still runs; then only
    side talk (the patient out of view). Returns the release of the lookup and the robot audio heard so far."""
    relay.tools = ToolRegistry(Link(), Backend(), monotonic=w.clock)
    done = asyncio.Event()

    async def get_weather(location=None):
        await done.wait()
        return {"place": location, "temperature_c": 23}
    relay.tools._handlers["get_weather"] = get_weather
    await _live(w, _said("小慈，你可以幫我看花蓮的天氣"), _sound())
    await _step(w, relay, 1.0)
    await _step(w, relay, 2.0)
    lookup = asyncio.create_task(relay.tools.execute("get_weather", {"location": "花蓮"}))
    await _settle()
    w.look = OUT_OF_VIEW
    await _speak(w)
    assert relay._gate.state == attention.SIDE
    return done, lookup, len(w.robot.audio())


def test_a_lookups_answer_after_the_names_carry_is_still_played(gated):
    """Chat aeae6a52, 17 Nov 2026: out of view, 「小慈，你可以幫我看花蓮的…」 got 「好，我來看看喔。」, and the weather came
    10.8 s later, once the name's carry was over: it was dropped as an answer to side talk. A lookup still running (or
    just ended) is owed: neither the side pause nor the side-talk rule cuts its answer."""
    async def scenario():
        relay, running = await _start(gated)
        await _stretch(gated, relay)
        done, lookup, heard = await _lookup_running(gated, relay)
        await _step(gated, relay, 5.0)                             # under get_weather's 6 s cap (19 Nov 2026)
        assert relay._phase == "running"                          # the running lookup is owed its answer
        done.set()
        await lookup
        await _live(gated, _sound())                               # the weather
        await _step(gated, relay, 1.0)
        assert len(gated.robot.audio()) > heard and relay._gate.suppressed == 0
        await _end(gated, running)

    asyncio.run(scenario())


def test_a_lookup_started_before_a_name_taken_for_a_sound_alike_is_not_owed(gated):
    async def scenario():
        relay, running = await _start(gated)
        await _stretch(gated, relay)
        done, lookup, heard = await _lookup_running(gated, relay)
        relay._name_rejected(None)                                 # its words may never have been meant for 小慈
        done.set()
        await lookup
        await _live(gated, _sound())
        await _step(gated, relay, 1.0)
        assert len(gated.robot.audio()) == heard and relay._gate.suppressed == 1
        await _end(gated, running)

    asyncio.run(scenario())


def test_turning_the_switch_off_during_the_chat_stops_the_gate_and_the_listening(gated):
    async def scenario():
        relay, running = await _start(gated)
        client = await _stretch(gated, relay)
        gated.db.attention = False
        await _step(gated, relay, live_session.ACCESS_RECHECK_SECONDS)
        await relay._access_check
        assert relay._gate is None and gated.side.closed
        gated.look = TURNED
        await _speak(gated)
        frame = _pcm(900, 40)
        await _mic(gated, [frame])
        assert client.audio[-1] == frame                           # everything reaches GPT-Live, as before
        await _end(gated, running)

    asyncio.run(scenario())


@pytest.mark.parametrize("stretch", [False, True])
def test_turning_attention_on_mid_chat_filters_within_one_recheck(gated, stretch):
    async def scenario():
        gated.switch = gated.db.attention = False
        relay, running = await _start(gated)
        client = await _stretch(gated, relay) if stretch else None
        assert relay._gate is None
        gated.look = TURNED
        gated.db.attention = True   # the re-check's read, not the startup callback
        await _step(gated, relay, live_session.ACCESS_RECHECK_SECONDS)
        await relay._access_check
        assert relay._gate is not None and relay._side is gated.side
        assert relay._phase == ("running" if stretch else "paused")
        frame = _pcm(900, 40)
        before = len(client.audio) if client else 0
        await _mic(gated, [frame])   # even before the next speech onset, the new gate filters
        if client:
            assert client.audio[before:] == [bytes(len(frame))]
        await _speak(gated)
        await _mic(gated, [frame])
        assert relay._gate.state == attention.SIDE
        assert gated.side.fed and all(side for _, side, _ in gated.side.fed)
        if client:
            assert client.audio[-1] == bytes(len(frame))
            assert gated.clients == [client]   # the existing stretch was not restarted
        else:
            assert gated.clients == [] and relay._phase == "paused"
        await _end(gated, running)

    asyncio.run(scenario())


def test_attention_can_be_turned_on_again_after_being_turned_off(gated):
    async def scenario():
        relay, running = await _start(gated)
        first_gate, first_side = relay._gate, gated.side
        gated.db.attention = False
        await relay._check_access()
        assert relay._gate is None and relay._side is None and first_side.closed
        gated.side = FakeSide()
        gated.db.attention = True
        await relay._check_access()
        assert relay._gate is not None and relay._gate is not first_gate
        assert relay._side is gated.side and not gated.side.closed
        gated.look = TURNED
        await _speak(gated)
        assert relay._phase == "paused" and gated.clients == []
        await _end(gated, running)

    asyncio.run(scenario())


def test_mid_chat_gate_filters_while_listener_loads_and_discards_unsent_audio(gated, monkeypatch):
    async def scenario():
        gated.switch = gated.db.attention = False
        relay, running = await _start(gated)
        async def wake_on(u_id):
            return True

        relay.wake_on = wake_on
        relay._waived = True
        entered, release = asyncio.Event(), asyncio.Event()

        async def loading(factory):
            entered.set()
            await release.wait()
            return factory()

        monkeypatch.setattr(live_session.asyncio, "to_thread", loading)
        frame = _pcm(900, 40)
        relay._keep(frame)
        relay._queue_live(frame)
        gated.db.attention = True
        checking = asyncio.create_task(relay._check_access())
        await asyncio.wait_for(entered.wait(), 5)   # a re-check that never opens the gate fails here, never hangs
        assert relay._gate is not None and not relay._gate_open()
        assert relay._side is None and not relay._wake_by_name
        assert not relay._pre_roll and relay._pre_roll_bytes == 0
        assert not relay._outbound and relay._outbound_bytes == 0
        release.set()
        await checking
        assert relay._side is gated.side and relay._wake_by_name
        assert relay._gate.unseen_caller == relay._waived
        await _end(gated, running)

    asyncio.run(scenario())


def test_attention_gate_is_built_only_by_open_attention():
    import ast
    from pathlib import Path

    app = Path(__file__).resolve().parents[1] / "app"
    owners = []
    for path in app.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8-sig"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and (
                    isinstance(node.func, ast.Attribute) and node.func.attr == "AttentionGate"
                    or isinstance(node.func, ast.Name) and node.func.id == "AttentionGate"):
                owners.append((path.relative_to(app).as_posix(), node.lineno))
    tree = ast.parse((app / "services/live_session.py").read_text(encoding="utf-8-sig"))
    owner = next(node for node in ast.walk(tree)
                 if isinstance(node, ast.AsyncFunctionDef) and node.name == "_open_attention")
    assert len(owners) == 1
    assert owners[0][0] == "services/live_session.py"
    assert owner.lineno < owners[0][1] <= owner.end_lineno


def test_shadow_mode_decides_and_logs_but_changes_nothing(gated, monkeypatch, caplog):
    monkeypatch.setattr(config, "LIVE_ATTENTION", "shadow")

    async def scenario():
        gated.look = TURNED
        relay, running = await _start(gated)
        assert relay._shadow
        await _speak(gated)
        await relay._starting                                      # side talk starts a stretch, as before
        frame = _pcm(900, 40)
        await _mic(gated, [frame])
        assert gated.clients[-1].audio[-1] == frame
        await _end(gated, running)

    with caplog.at_level(logging.INFO):
        asyncio.run(scenario())
    assert "attention side (averted" in caplog.text and "[shadow]" in caplog.text


def test_off_for_everyone_never_asks_the_switch(gated, monkeypatch):
    monkeypatch.setattr(config, "LIVE_ATTENTION", "off")

    async def scenario():
        relay, running = await _start(gated)
        assert relay._gate is None
        for enabled in (False, True):
            gated.db.attention = enabled
            await _step(gated, relay, live_session.ACCESS_RECHECK_SECONDS)
            await relay._access_check
            assert relay._gate is None and relay._side is None
        await _end(gated, running)

    asyncio.run(scenario())


def test_each_patient_turn_keeps_its_decision_and_the_chat_its_counts(gated):
    async def scenario():
        relay, running = await _start(gated)
        await _stretch(gated, relay)
        await _live(gated, _said("今天天氣很好"))
        await _step(gated, relay, live_session.TURN_GAP_SECONDS + 0.1)
        (turn,) = [turn for turn in gated.db.turns if turn["role"] == "patient"]
        assert turn["metrics"]["gate"]["decision"] == attention.ENGAGED
        assert turn["metrics"]["gate"]["reason"] == "look" and turn["metrics"]["gate"]["faces"] == 2
        await _end(gated, running)
        live = gated.db.chat()["live"]["attention"]
        assert live["decisions"] == {"look": 1} and live["listener"] and not live["shadow"]
        assert set(live) == {"decisions", "side_seconds", "backfills", "suppressed", "false_names", "shadow",
                             "listener", "dropped_frames", "reactions"}

    asyncio.run(scenario())


# ── 小慈's body language for side talk (robot app 0.15.1 announces `react` and `footing`) ──

async def _start_with(w, features):
    START.update({"features": features})
    try:
        return await _start(w)
    finally:
        START.pop("features", None)


def test_side_talk_brings_the_bystander_posture_and_a_little_reaction_and_xiaoci_turns_back(gated):
    async def scenario():
        gated.look = TURNED._replace(others_x=0.8)
        relay, running = await _start_with(gated, ["react", "footing"])
        await _speak(gated)
        await _step(gated, relay, 1.0)
        assert gated.robot.json("footing") == []                   # not yet: side talk only just began
        await _step(gated, relay, 2.5)
        assert gated.robot.json("footing") == [{"type": "footing", "state": "side",
                                                "side": attention.footing_side(gated.look)}]
        now = gated.clock.now
        gated.side.events.append({"kind": "segment", "start": now - 2.0, "end": now, "side": True,
                                  "text": "哈哈哈，太好笑了", "lang": "zh", "emotion": "HAPPY", "event": "Laughter",
                                  "ms": 50})
        await _step(gated, relay)
        await _step(gated, relay, 1.0)
        (react,) = gated.robot.json("react")
        assert react["kind"] == "laugh" and react["variant"] in ("giggle", "bob", "perk")
        gated.side.events.append({"kind": "segment", "start": now, "end": now + 1.0, "side": True,
                                  "text": "真的好開心", "lang": "zh", "emotion": "HAPPY", "event": "Speech", "ms": 50})
        await _step(gated, relay, 2.0)
        await _step(gated, relay, 1.0)
        assert len(gated.robot.json("react")) == 1                 # the next one waits REACT_GAP_SECONDS
        gated.look = FACING
        await _speak(gated)                                        # someone turns to 小慈
        assert gated.robot.json("footing")[-1] == {"type": "footing", "state": "engaged"}
        await _end(gated, running)
        assert gated.db.chat()["live"]["attention"]["reactions"] == {"laugh": 1}

    asyncio.run(scenario())


def test_a_robot_that_does_not_announce_them_gets_neither(gated):
    async def scenario():
        gated.look = TURNED
        relay, running = await _start(gated)                        # robot app 0.15.0: no features
        await _speak(gated)
        await _step(gated, relay, 5.0)
        now = gated.clock.now
        gated.side.events.append({"kind": "segment", "start": now - 2.0, "end": now, "side": True,
                                  "text": "哈哈哈", "lang": "zh", "emotion": "HAPPY", "event": "Laughter", "ms": 50})
        await _step(gated, relay)
        await _step(gated, relay, 1.0)
        assert gated.robot.json("react") == [] and gated.robot.json("footing") == []
        await _end(gated, running)

    asyncio.run(scenario())


def test_no_reaction_while_xiaoci_speaks_or_nobody_is_in_view(gated):
    async def scenario():
        gated.look = TURNED
        relay, running = await _start_with(gated, ["react", "footing"])
        await _speak(gated)
        now = gated.clock.now
        gated.side.events.append({"kind": "segment", "start": now - 2.0, "end": now, "side": True,
                                  "text": "哈哈哈", "lang": "zh", "emotion": "HAPPY", "event": "Laughter", "ms": 50})
        await _step(gated, relay)
        gated.robot.inbox.put_nowait({"type": "playing"})           # 小慈's own line plays meanwhile
        await _settle()
        await _step(gated, relay, 1.0)
        assert gated.robot.json("react") == []                      # dropped, not postponed
        await _end(gated, running)

    asyncio.run(scenario())


# ── the lone patient turning away keeps 小慈 following them (the user's decision of 17 Nov 2026) ──
# The robot stops following the patient's face while the bystander posture shows (robot app 0.18.5): it no longer
# comes for a patient alone in view who turns their head away, and a patient seen looking back lifts it without a word.
# What GPT-Live hears does not change.

ALONE_TURNED = attention.Look(faces=1, patient=True, yaw=0.50, width=0.20, age=0.2)
ALONE_SIDEWAYS = attention.Look(faces=1, patient=True, yaw=0.25, width=0.20, age=0.2)


def test_the_lone_patient_turning_away_never_brings_the_bystander_posture(gated):
    async def scenario():
        relay, running = await _start_with(gated, ["footing"])
        client = await _stretch(gated, relay)
        gated.look = ALONE_TURNED
        gated.clock.now += 3
        await _speak(gated)
        assert (relay._gate.state, relay._gate.reason) == (attention.SIDE, "averted")   # still side talk ...
        frame = _pcm(900, 40)
        await _mic(gated, [frame])
        assert client.audio[-1] == bytes(len(frame))                # ... which GPT-Live hears as silence
        await _step(gated, relay, 5.0)
        assert gated.robot.json("footing") == []                    # but 小慈 keeps following the patient
        gated.look = TURNED                                         # someone else comes into view: the posture,
        await _step(gated, relay, 0.1)                              # once the patient has not been alone or
        assert gated.robot.json("footing") == []                    # facing 小慈 for FOOTING_AFTER_SECONDS
        await _step(gated, relay, live_session.overhear.FOOTING_AFTER_SECONDS)
        assert gated.robot.json("footing")[-1]["state"] == "side"
        await _end(gated, running)

    asyncio.run(scenario())


def test_a_patient_seen_looking_back_lifts_the_bystander_posture_without_a_word(gated):
    async def scenario():
        gated.look = TURNED._replace(others_x=0.8)
        relay, running = await _start_with(gated, ["footing"])
        await _speak(gated)
        await _step(gated, relay, 3.5)
        assert gated.robot.json("footing")[-1]["state"] == "side"
        gated.look = FACING                                         # the patient looks at 小慈 again, saying nothing
        await _step(gated, relay, 0.1)
        assert gated.robot.json("footing")[-1] == {"type": "footing", "state": "engaged"}
        assert relay._gate.state == attention.SIDE                  # what GPT-Live hears waits for the next onset
        gated.look = TURNED._replace(others_x=0.8)                  # a glance away does not bring it back ...
        await _step(gated, relay, 0.1)
        await _step(gated, relay, 2.0)
        assert gated.robot.json("footing")[-1]["state"] == "engaged"
        await _step(gated, relay, 1.0)                              # ... looking away for FOOTING_AFTER_SECONDS does
        assert [move["state"] for move in gated.robot.json("footing")] == ["side", "engaged", "side"]
        await _end(gated, running)

    asyncio.run(scenario())


def test_the_lone_patient_back_in_view_lifts_a_posture_side_talk_out_of_view_brought(gated):
    async def scenario():
        gated.look = OUT_OF_VIEW
        relay, running = await _start_with(gated, ["footing"])
        await _speak(gated)
        await _step(gated, relay, 3.5)
        assert gated.robot.json("footing")[-1]["state"] == "side"   # someone speaks with the patient out of view
        gated.look = ALONE_SIDEWAYS                                 # the patient is back, alone, not turned away
        await _step(gated, relay, 0.1)
        assert [move["state"] for move in gated.robot.json("footing")] == ["side", "engaged"]
        gated.look = ALONE_TURNED                                   # and turns their head away: nothing comes back
        await _step(gated, relay, 5.0)
        assert [move["state"] for move in gated.robot.json("footing")] == ["side", "engaged"]
        await _end(gated, running)

    asyncio.run(scenario())


@pytest.mark.parametrize("engaged", [False, True])
def test_only_engaged_onsets_extend_a_held_patient_reply(gated, engaged):
    async def scenario():
        relay, running = await _start(gated)
        await _stretch(gated, relay)
        await _live(gated, _said("今天出門了"), _reachy("去哪裡呢？"), _sound())
        segment = relay._segment
        assert segment.held and segment.released_at is None
        gated.look = FACING if engaged else OUT_OF_VIEW   # no name: out of view is side talk
        relay._barge.last_voice = float("-inf")   # forget the onset that started the stretch (same fake instant)
        await _speak(gated)
        assert (relay._gate.state == attention.ENGAGED) is engaged
        assert relay._segment is segment and not segment.dropped
        assert relay._barge.waiting(gated.clock.now) is engaged   # side talk never extends the hold
        await _step(gated, relay, live_session.HOLD_SECONDS + .01)
        assert gated.robot.audio()
        assert relay._barge.cuts == 0
        await _end(gated, running)

    asyncio.run(scenario())
