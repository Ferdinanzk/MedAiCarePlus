"""Cross-state reply regressions using the real relay and its fake device/upstream."""

import asyncio

from tests.test_live_relay_chat import _begin, _live, _over, _reachy, _said, _sound, _step
from tests.test_live_safety import safe  # noqa: F401
from tests.test_live_relay_chat import world  # noqa: F401
from tests.test_live_companion import companion, cold_start, _start, _speak  # noqa: F401
from tests.test_live_relay_chat import _pcm, _settle
from app.services import live_barge_in, live_session


def test_screening_dropped_words_never_become_heard_history_or_a_played_end(safe, monkeypatch):
    async def scenario():
        relay, running = await _begin(safe)
        ended = []
        original = relay._sound_ended

        async def sound_ended(now, suppressed=False):
            ended.append(suppressed)
            await original(now, suppressed)

        monkeypatch.setattr(relay, "_sound_ended", sound_ended)
        unheard = "我陪著你。"
        heard = "你很想念他。"
        await _live(safe, _said("真是想死"), _reachy(unheard), _sound())
        await _step(safe, relay, .375)
        await _live(safe, _said("他"))
        await _step(safe, relay, .375)
        assert safe.robot.audio() == [] and relay._segment is None
        assert ended == [True], "an unheard reply must not open an attention follow-up"
        await _step(safe, relay, .125)
        assert relay._hit_at is None
        # Text precedes its replacement audio; separating it must preserve the
        # old not-played mark without attaching it to the answer the robot says.
        await _live(safe, _reachy(heard), _sound())
        await _step(safe, relay, live_session.HOLD_SECONDS)
        assert safe.robot.audio()
        safe.robot.inbox.put_nowait({"type": "end", "reason": "stopped"})
        await _over(safe, running)
        rows = {row["text"]: row for row in safe.db.turns}
        assert rows[unheard]["metrics"]["live"]["suppressed"] is True
        assert not rows[heard]["metrics"]["live"].get("suppressed")
        history = [row["text"] for row in await relay._history()]
        assert unheard not in history and heard in history

    asyncio.run(scenario())


def test_audible_reply_can_be_interrupted_while_startup_microphone_backlog_drains(companion):
    async def scenario():
        sender_wait = asyncio.Event()

        async def sleep(seconds):
            await sender_wait.wait()
            companion.clock.now += seconds
            await asyncio.sleep(0)

        companion.sleep = sleep
        relay, running = await _start(companion)
        relay._features = {live_barge_in.FEATURE}
        relay._set_pre_roll([_pcm(500, 100)] * 10)
        await _speak(companion)
        assert relay._phase == "starting" and companion.clients[0].audio
        await _live(companion, _said("今天去公園"), _reachy("公園好玩嗎？"), _sound())
        await _step(companion, relay, live_session.HOLD_SECONDS + .01)
        assert companion.robot.audio() and relay._phase == "starting"
        companion.robot.inbox.put_nowait({"type": "playing"})
        await _settle()
        await _speak(companion)
        assert companion.robot.json("flush")[-1]["reason"] == live_barge_in.FEATURE
        assert relay._barge.owed and relay._barge.cuts == 1
        sender_wait.set()
        await relay._starting
        companion.robot.inbox.put_nowait({"type": "end", "reason": "stopped"})
        await _over(companion, running)

    asyncio.run(scenario())


def test_screening_drops_only_unheard_continuation_without_hiding_earlier_sound(safe, monkeypatch):
    async def scenario():
        relay, running = await _begin(safe)
        ended = []
        original = relay._sound_ended

        async def sound_ended(now, suppressed=False):
            ended.append(suppressed)
            await original(now, suppressed)

        monkeypatch.setattr(relay, '_sound_ended', sound_ended)
        heard, tail = "我在聽。", "您慢慢說。"
        await _live(safe, _said("好久沒看到孫子了，"), _reachy(heard), _sound())
        await _step(safe, relay, live_session.HOLD_SECONDS)
        assert safe.robot.audio() and relay._segment is None
        await _live(safe, _said("真是想死"), _reachy(tail), _sound())
        segment = relay._segment
        assert not segment.held and segment.released_at is None
        await _step(safe, relay, .375)
        await _live(safe, _said("他"))
        await _step(safe, relay, .375)
        assert segment.dropped and segment.suppressed and ended == [False, True]
        assert len(safe.robot.audio()) == 1
        await _step(safe, relay, .125)
        assert relay._hit_at is None
        safe.robot.inbox.put_nowait({'type': 'end', 'reason': 'stopped'})
        await _over(safe, running)
        row = next(row for row in safe.db.turns if row['text'].startswith(heard))
        assert row['metrics']['live']['cut']
        assert not row['metrics']['live'].get('suppressed')
        assert any(row['text'].startswith(heard) for row in await relay._history())

    asyncio.run(scenario())
