"""Accepted name backfills must participate in negotiated live interruption."""

import asyncio

import pytest

from tests.test_live_attention import (OUT_OF_VIEW, _end, _mic, _start, _stretch, gated,
                                      cold_start, companion, safe, world)  # noqa: F401
from tests.test_live_companion import _speak
from tests.test_live_relay_chat import _begin, _live, _pcm, _reachy, _said, _settle, _sound, _step
from tests.test_live_mood import SAD_WORDS, _texts, notes  # noqa: F401
from app import config
from app.services import attention, live_barge_in, live_session


@pytest.mark.parametrize("recognition", ["spotter", "transcript"])
def test_a_name_accepted_after_rejected_onset_interrupts_the_playing_reply(gated, monkeypatch, recognition):
    async def scenario():
        monkeypatch.setattr(config, "LIVE_ENERGY_GATE", "shadow")
        monkeypatch.setattr(live_session.live_reply_hold, "_hold", False)
        relay, running = await _start(gated)
        try:
            client = await _stretch(gated, relay)
            relay._features = relay._features | {live_barge_in.FEATURE}
            await relay._on_robot_message({"type": "speech_state", "speaking": False})
            await _step(gated, relay, live_barge_in.TURN_QUIET_SECONDS + .01)
            await _live(gated, _said("今天天氣如何"), _reachy("今天可以去公園散步"), _sound())
            assert relay._segment is not None and relay._segment.released_at is not None
            assert gated.robot.audio()
            gated.look = OUT_OF_VIEW
            await _speak(gated)
            assert relay._gate.state == attention.SIDE
            assert gated.robot.json("flush") == []
            await _mic(gated, [_pcm(800, 100), _pcm(900, 100)])
            now = gated.clock.now
            if recognition == "spotter":
                event = {"kind": "name", "word": "小慈", "at": now, "start": now - .2}
            else:
                event = {"kind": "segment", "text": "小慈，我還沒說完", "start": now - .2,
                         "end": now, "side": True}
            gated.side.events.append(event)
            await _step(gated, relay)
            if relay._backfill is not None:
                await relay._backfill
            assert relay._gate.state == attention.ENGAGED and relay._gate.reason == "name"
            assert any(frame == _pcm(900, 100) for frame in client.audio), "Accepted name audio was backfilled"
            assert {"type": "flush", "reason": live_barge_in.FEATURE} in gated.robot.json("flush")
            assert relay._barge.cuts == 1 and relay._barge.owed
        finally:
            await _end(gated, running)

    asyncio.run(scenario())


def test_a_second_name_interrupts_even_while_the_first_backfill_is_still_sending(gated, monkeypatch):
    async def scenario():
        monkeypatch.setattr(config, "LIVE_ENERGY_GATE", "shadow")
        monkeypatch.setattr(live_session.live_reply_hold, "_hold", False)
        relay, running = await _start(gated)
        sending = asyncio.Event()
        try:
            client = await _stretch(gated, relay)
            relay._features = relay._features | {live_barge_in.FEATURE}
            original = client.send_audio

            async def slow_send(pcm):
                await sending.wait()
                await original(pcm)

            monkeypatch.setattr(client, "send_audio", slow_send)
            gated.look = OUT_OF_VIEW
            await _speak(gated)
            await _mic(gated, [_pcm(800, 100), _pcm(900, 100)])
            now = gated.clock.now
            gated.side.events.append({"kind": "segment", "text": "小慈，請聽我說", "start": now - .2,
                                      "end": now, "side": True})
            await _step(gated, relay)
            assert relay._backfilling and not relay._backfill.done()
            await relay._on_robot_message({"type": "speech_state", "speaking": False})
            await _step(gated, relay, live_barge_in.TURN_QUIET_SECONDS + .01)
            await _live(gated, _reachy("我正在聽"), _sound())
            assert relay._segment.released_at is not None
            # A quiet onset can still be recovered by the server's later name transcript.
            monkeypatch.setattr(config, "LIVE_ENERGY_GATE", "on")
            monkeypatch.setattr(relay, "_onset_energy", lambda now: {"loud": False, "floor": None})
            await _speak(gated)
            assert relay._gate.state == attention.SIDE and not relay._barge.accepting
            gated.clock.now += .1
            now = gated.clock.now
            gated.side.events.append({"kind": "segment", "text": "小慈，我還沒說完", "start": now - .1,
                                      "end": now, "side": True})
            await _step(gated, relay)
            assert relay._backfilling
            assert {"type": "flush", "reason": live_barge_in.FEATURE} in gated.robot.json("flush")
            assert relay._barge.cuts == 1 and relay._barge.accepting
        finally:
            sending.set()
            await _settle()
            await _end(gated, running)

    asyncio.run(scenario())


def test_a_name_accepted_during_connect_keeps_the_current_speech_state(gated, monkeypatch):
    async def scenario():
        monkeypatch.setattr(config, "LIVE_ENERGY_GATE", "shadow")
        relay, running = await _start(gated)
        gated.start_gate = asyncio.Event()
        try:
            relay._features = relay._features | {live_barge_in.FEATURE}
            await _speak(gated)
            assert relay._phase == "starting"
            gated.look = OUT_OF_VIEW
            await _speak(gated)
            assert relay._gate.state == attention.SIDE and not relay._barge.accepting
            await _mic(gated, [_pcm(900, 100)])
            now = gated.clock.now
            gated.side.events.append({"kind": "name", "word": "小慈", "at": now, "start": now - .1})
            await _step(gated, relay)
            assert relay._phase == "starting" and relay._gate.state == attention.ENGAGED
            assert relay._barge.accepting and relay._barge.last_voice == now
            assert gated.robot.json("flush") == []  # no reply exists to interrupt during connect
        finally:
            gated.start_gate.set()
            if relay._starting is not None:
                await relay._starting
            await _end(gated, running)

    asyncio.run(scenario())


def test_a_transport_gap_keeps_mood_note_held_until_robot_playback_is_idle(world, notes, monkeypatch):
    async def scenario():
        monkeypatch.setattr(live_session.live_reply_hold, "_hold", False)
        relay, running = await _begin(world)
        try:
            relay.face = lambda u_id, since=None: None
            await _live(world, _said("我今天很難過"), _reachy("我在這裡陪您慢慢聊"), _sound())
            assert world.robot.audio() and relay._mood_held is not None and notes == []
            world.robot.inbox.put_nowait({"type": "playing"})
            await _settle()
            await _step(world, relay, max(live_session.TAIL_SECONDS, live_session.QUIET_SECONDS) + .1)
            assert relay._segment is None and relay._robot_playing
            assert notes == [], "An upstream audio gap is not the end of actual playback"
            world.robot.inbox.put_nowait({"type": "idle"})
            await _settle()
            assert _texts(notes) == [SAD_WORDS] and relay._mood_held is None
        finally:
            await _end(world, running)

    asyncio.run(scenario())
