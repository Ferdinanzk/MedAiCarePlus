"""Deterministic uplink/downlink races at the real robot protocol's send boundary."""

import asyncio

import pytest

from tests.test_live_relay_chat import DEVICE, FakeRobot, _pcm
from app import config
from app.services import live_barge_in, live_session


def live(monkeypatch):
    now = [10.0]
    robot = FakeRobot()
    relay = live_session.LiveRelay(robot, DEVICE, clock=lambda: now[0])
    relay._phase = 'running'
    relay._features = {live_barge_in.FEATURE}
    relay._onset_energy = lambda now: {'loud': True, 'floor': 1}
    monkeypatch.setattr(config, 'LIVE_ENERGY_GATE', 'on')
    return relay, robot, now


def reply(relay, *, held=True, hold_seconds=live_session.HOLD_SECONDS):
    segment = relay._segment = live_session._Segment(
        onset=1, last_signal=1, last_audio=1, held=held, hold_seconds=hold_seconds)
    segment.queue.extend([_pcm(3000), _pcm(3500)])
    return segment


async def recover_after_quiet(relay, now):
    now[0] += live_barge_in.TURN_QUIET_SECONDS + .01
    await relay._barge.recover(relay, now[0])
    now[0] += live_barge_in.RECOVERY_SECONDS + .01
    await relay._barge.recover(relay, now[0])


def test_old_audio_completion_keeps_new_interruption_recovery(monkeypatch):
    async def scenario():
        relay, robot, now = live(monkeypatch)
        segment = reply(relay)
        entered, release = asyncio.Event(), asyncio.Event()
        original_send = robot.send_bytes

        async def blocked_send(data):
            entered.set()
            await release.wait()
            await original_send(data)

        robot.send_bytes = blocked_send
        drain = asyncio.create_task(relay._drain(segment))
        await entered.wait()
        onset = asyncio.create_task(relay._on_robot_message({'type': 'speech'}))
        await asyncio.sleep(0)
        assert segment.interrupted and relay._barge.owed
        release.set()
        await asyncio.gather(drain, onset)
        assert robot.audio() == [_pcm(3000)]  # in flight was unavoidable; its queued tail was cut
        assert robot.json('flush') == [{'type': 'flush', 'reason': 'barge_in'}]
        relay._segment = None
        await recover_after_quiet(relay, now)
        assert [message['reason'] for message in robot.json('say')] == ['repeat']
        assert relay._barge.recoveries == 1 and not relay._barge.owed
        assert relay.outcome is None

    asyncio.run(scenario())


@pytest.mark.parametrize('held', [True, False])
@pytest.mark.parametrize('hold_seconds', [live_session.HOLD_SECONDS, 0.0])
@pytest.mark.parametrize('prior_playback', [True, False])
def test_unheard_reply_waiting_for_send_lock_survives_onset(monkeypatch, held, hold_seconds, prior_playback):
    async def scenario():
        relay, robot, now = live(monkeypatch)
        monkeypatch.setattr(live_session.live_reply_hold, '_hold', hold_seconds > 0)
        prior = [_pcm(2000)] if prior_playback else []
        if prior_playback:
            await robot.send_bytes(prior[0])
            await relay._on_robot_message({'type': 'playing'})
        await relay._send_lock.acquire()
        if held:
            segment = reply(relay, hold_seconds=hold_seconds)
            drain = asyncio.create_task(relay._drain(segment))
        else:
            relay._armed = False
            drain = asyncio.create_task(relay._on_audio(_pcm(3000)))
        await asyncio.sleep(0)
        segment = relay._segment
        assert segment.released_at is None and robot.audio() == prior
        expected = list(segment.queue)
        onset = asyncio.create_task(relay._on_robot_message({'type': 'speech'}))
        await asyncio.sleep(0)
        relay._send_lock.release()
        await asyncio.gather(drain, onset)
        assert not segment.interrupted and not segment.suppressed
        assert robot.json('flush') == ([{'type': 'flush', 'reason': 'barge_in'}] if prior_playback else [])
        assert relay._barge.owed is prior_playback
        if prior_playback:   # the earlier sound's flush goes first; the reply follows it, without a wait for quiet
            assert segment.queue and segment.released_at is None and robot.audio() == prior
            await relay._on_robot_message({'type': 'idle'})
            await relay._drain(segment)
        assert robot.audio() == prior + expected
        assert segment.released_at == now[0] and not segment.queue
        assert not relay._barge.owed
        assert not relay._armed, 'the preserved answer must not leave a nonexistent replacement pending'

    asyncio.run(scenario())


@pytest.mark.parametrize('held,hold_seconds', [(False, live_session.HOLD_SECONDS), (True, 0.0), (False, 0.0)])
def test_unheld_or_disabled_hold_reply_still_sends_immediately(monkeypatch, held, hold_seconds):
    async def scenario():
        relay, robot, now = live(monkeypatch)
        segment = reply(relay, held=held, hold_seconds=hold_seconds)
        segment.onset = now[0]
        await relay._drain(segment)
        assert robot.audio() == [_pcm(3000), _pcm(3500)]
        assert segment.released_at == now[0]
        assert relay._reply_metrics['hold_ms'] == 0

    asyncio.run(scenario())


@pytest.mark.parametrize('protection', ['legacy', 'own_line'])
@pytest.mark.parametrize('already_owed', [True, False])
def test_prior_playback_keeps_legacy_and_own_line_interruption_protection(monkeypatch, protection, already_owed):
    async def scenario():
        relay, robot, now = live(monkeypatch)
        segment = reply(relay, held=False)
        relay._robot_playing = True
        relay._barge.owed = already_owed
        if protection == 'legacy':
            relay._features.clear()
        else:
            relay._speaking_until = now[0] + 1
        await relay._on_robot_message({'type': 'speech'})
        assert not robot.json('flush')
        assert len(segment.queue) == 2 and not segment.interrupted and not segment.suppressed
        assert relay._barge.owed is already_owed

    asyncio.run(scenario())


def test_flushing_prior_playback_keeps_recovery_if_preserved_reply_is_later_suppressed(monkeypatch):
    async def scenario():
        relay, robot, now = live(monkeypatch)
        segment = reply(relay, held=False)
        relay._robot_playing = relay._barge.owed = True
        await relay._on_robot_message({'type': 'speech'})
        assert robot.json('flush') == [{'type': 'flush', 'reason': 'barge_in'}]
        assert relay._barge.owed and segment.queue and not segment.interrupted
        segment.suppressed = True  # a later attention decision rejects this pending continuation
        await relay._drain(segment)
        assert not segment.queue and relay._barge.owed and not robot.audio()
        relay._segment = None
        await relay._on_robot_message({'type': 'idle'})
        await recover_after_quiet(relay, now)
        assert [message['reason'] for message in robot.json('say')] == ['repeat']

    asyncio.run(scenario())


@pytest.mark.parametrize('held', [True, False])
def test_preserved_reply_cannot_overtake_pending_flush_after_quiet_gap(monkeypatch, held):
    async def scenario():
        relay, robot, now = live(monkeypatch)
        segment = reply(relay, held=held)
        relay._robot_playing = True
        await relay._send_lock.acquire()
        draining = asyncio.create_task(relay._drain(segment))
        await asyncio.sleep(0)
        onset = asyncio.create_task(relay._on_robot_message({'type': 'speech'}))
        await asyncio.sleep(0)
        now[0] += live_barge_in.TURN_QUIET_SECONDS + .1
        relay._send_lock.release()
        await asyncio.gather(draining, onset)
        flush = {'type': 'flush', 'reason': 'barge_in'}
        assert robot.sent == [flush] and segment.queue and relay._barge.owed
        await relay._drain(segment)
        assert robot.sent == [flush, _pcm(3000), _pcm(3500)]
        assert not relay._barge.owed and not relay._armed

    asyncio.run(scenario())


@pytest.mark.parametrize('failure', ['cancel', 'disconnect'])
def test_failed_or_cancelled_flush_releases_its_pending_barrier(monkeypatch, failure):
    async def scenario():
        relay, robot, now = live(monkeypatch)
        segment = reply(relay, held=False)
        relay._robot_playing = True
        entered, release = asyncio.Event(), asyncio.Event()

        async def blocked_flush(message):
            entered.set()
            await release.wait()
            raise OSError('connection gone')

        robot.send_json = blocked_flush
        onset = asyncio.create_task(relay._on_robot_message({'type': 'speech'}))
        await entered.wait()
        now[0] += live_barge_in.TURN_QUIET_SECONDS + .1
        assert relay._barge.holding(segment)
        if failure == 'cancel':
            onset.cancel()
            with pytest.raises(asyncio.CancelledError):
                await onset
        else:
            release.set()
            await onset
            assert relay.outcome.reason == 'disconnected'
        assert not relay._barge.holding(segment)
        assert relay._barge.owed and segment.queue and not robot.audio()

    asyncio.run(scenario())


def test_cancelling_one_of_two_flushes_does_not_release_the_other_barrier(monkeypatch):
    async def scenario():
        relay, robot, now = live(monkeypatch)
        segment = reply(relay, held=False)
        relay._robot_playing = True
        entered = asyncio.Queue()
        release = asyncio.Event()
        original_send = robot.send_json

        async def blocked_flush(message):
            entered.put_nowait(True)
            await release.wait()
            await original_send(message)

        robot.send_json = blocked_flush
        first = asyncio.create_task(relay._on_robot_message({'type': 'speech'}))
        await entered.get()
        second = asyncio.create_task(relay._on_robot_message({'type': 'speech'}))
        await asyncio.sleep(0)
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first
        await entered.get()
        now[0] += live_barge_in.TURN_QUIET_SECONDS + .1
        assert relay._barge.holding(segment)
        release.set()
        await second
        assert not relay._barge.holding(segment)
        await relay._drain(segment)
        assert robot.sent == [{'type': 'flush', 'reason': 'barge_in'}, _pcm(3000), _pcm(3500)]

    asyncio.run(scenario())


@pytest.mark.parametrize('replacement_arrives', [True, False])
def test_stalled_flush_does_not_start_recovery_until_it_can_finish(monkeypatch, replacement_arrives):
    async def scenario():
        relay, robot, now = live(monkeypatch)
        await relay._drain(reply(relay, held=False))
        assert robot.audio() and not relay._robot_playing  # the playback receipt has not arrived yet
        entered, release = asyncio.Event(), asyncio.Event()
        original_send = robot.send_json

        async def blocked_flush(message):
            if message['type'] == 'flush':
                entered.set()
                await release.wait()
            await original_send(message)

        robot.send_json = blocked_flush
        onset = asyncio.create_task(relay._on_robot_message({'type': 'speech'}))
        await entered.wait()
        relay._segment = None  # the cut upstream sound ended while its flush remained stalled
        if replacement_arrives:
            await relay._on_audio(_pcm(4000))
            assert relay._segment.queue and relay._segment.released_at is None
        now[0] += live_barge_in.TURN_QUIET_SECONDS + .1
        await relay._barge.recover(relay, now[0])
        now[0] += live_barge_in.RECOVERY_SECONDS + .1
        recovery = asyncio.create_task(relay._barge.recover(relay, now[0]))
        await asyncio.sleep(0)
        release.set()
        await asyncio.gather(onset, recovery)
        assert robot.json('flush') == [{'type': 'flush', 'reason': 'barge_in'}]
        assert not robot.json('say'), 'a stalled flush must not consume the replacement-answer grace'
        assert relay._barge.owed and relay._barge.requested_at is None
        if replacement_arrives:
            await relay._drain(relay._segment)
            assert robot.audio()[-1] == _pcm(4000) and not relay._barge.owed
            await recover_after_quiet(relay, now)
            assert not robot.json('say')
        else:
            await relay._barge.recover(relay, now[0])
            now[0] += live_barge_in.RECOVERY_SECONDS - .01
            await relay._barge.recover(relay, now[0])
            assert not robot.json('say') and relay._barge.owed
            now[0] += .02
            await relay._barge.recover(relay, now[0])
            assert [message['reason'] for message in robot.json('say')] == ['repeat']
            assert not relay._barge.owed

    asyncio.run(scenario())


@pytest.mark.parametrize('negotiated', [True, False])
def test_without_the_safety_hold_a_reply_plays_at_once_while_the_patient_speaks(monkeypatch, negotiated):
    async def scenario():
        relay, robot, now = live(monkeypatch)
        monkeypatch.setattr(live_session.live_reply_hold, '_hold', False)
        relay._features = {live_barge_in.FEATURE} if negotiated else set()
        await relay._on_robot_message({'type': 'speech'})
        await relay._on_audio(_pcm(3000))
        assert robot.audio() == [_pcm(3000)]
        assert not robot.json('flush') and not relay._barge.owed

    asyncio.run(scenario())


@pytest.mark.parametrize('blocker', ['suppressed', 'confirming', 'screening', 'praise'])
def test_queued_audio_rechecks_suppression_and_safety_under_lock(monkeypatch, blocker):
    async def scenario():
        relay, robot, now = live(monkeypatch)
        segment = reply(relay)
        await relay._send_lock.acquire()
        drain = asyncio.create_task(relay._drain(segment))
        await asyncio.sleep(0)
        if blocker in {'suppressed', 'confirming'}:
            setattr(segment, blocker, True)
        elif blocker == 'screening':
            relay._hit_at = now[0]
        else:
            relay._praise_cut_at = now[0]
        relay._send_lock.release()
        await drain
        assert not robot.audio() and segment.released_at is None
        assert bool(segment.queue) is (blocker in {'confirming', 'screening'})

    asyncio.run(scenario())


@pytest.mark.parametrize('change', [
    'accepted_onset', 'side_talk', 'screening', 'ended', 'playing', 'goodbye', 'paused', 'gate_closed', 'own_line',
])
def test_queued_recovery_rechecks_current_speech_and_gates(monkeypatch, change):
    async def scenario():
        relay, robot, now = live(monkeypatch)
        relay._barge.owed, relay._barge.requested_at = True, 0
        await relay._send_lock.acquire()
        recovering = asyncio.create_task(relay._barge.recover(relay, now[0]))
        await asyncio.sleep(0)
        if change in {'accepted_onset', 'side_talk'}:
            relay._onset_energy = lambda now: {'loud': change == 'accepted_onset', 'floor': 1}
            await relay._on_robot_message({'type': 'speech'})
        elif change == 'screening':
            relay._hit_at = now[0]
        elif change == 'ended':
            relay._finish('end', 'stopped')
        elif change == 'playing':
            relay._robot_playing = True
        elif change == 'goodbye':
            relay._goodbye = True
        elif change == 'paused':
            relay._phase = 'paused'
        elif change == 'gate_closed':
            relay._gate_open = lambda: False
        else:
            relay._speaking_until = now[0] + 1
        relay._send_lock.release()
        await recovering
        sent = change == 'side_talk'  # rejected noise never postpones the patient's recovery
        assert bool(robot.json('say')) is sent
        assert relay._barge.recoveries == int(sent)
        assert relay._barge.owed is not sent

    asyncio.run(scenario())


def test_onset_during_inflight_repeat_keeps_new_recovery(monkeypatch):
    async def scenario():
        relay, robot, now = live(monkeypatch)
        relay._barge.owed, relay._barge.requested_at = True, 0
        entered, release = asyncio.Event(), asyncio.Event()
        original_send = robot.send_json

        async def blocked_send(message):
            entered.set()
            await release.wait()
            await original_send(message)

        robot.send_json = blocked_send
        recovering = asyncio.create_task(relay._barge.recover(relay, now[0]))
        await entered.wait()
        await relay._on_robot_message({'type': 'speech'})
        release.set()
        await recovering
        assert len(robot.json('say')) == 1  # transmission began before speech; it cannot be unsent
        assert relay._barge.owed and relay._barge.requested_at is None
        assert relay._barge.recoveries == 1

    asyncio.run(scenario())


@pytest.mark.parametrize('kind', ['audio', 'repeat'])
@pytest.mark.parametrize('failure', ['disconnect', 'cancel'])
def test_unsuccessful_send_never_settles_recovery(monkeypatch, kind, failure):
    async def scenario():
        relay, robot, now = live(monkeypatch)
        relay._barge.owed, relay._barge.requested_at = True, 0
        entered, release = asyncio.Event(), asyncio.Event()

        async def failed_send(data):
            entered.set()
            await release.wait()
            raise OSError('connection gone')

        if kind == 'audio':
            robot.send_bytes = failed_send
            operation = relay._drain(reply(relay))
        else:
            robot.send_json = failed_send
            operation = relay._barge.recover(relay, now[0])
        sending = asyncio.create_task(operation)
        await entered.wait()
        if failure == 'cancel':
            sending.cancel()
            with pytest.raises(asyncio.CancelledError):
                await sending
            assert relay.outcome is None
        else:
            release.set()
            await sending
            assert relay.outcome.reason == 'disconnected'
        assert not robot.audio() and not robot.json('say')
        assert relay._barge.owed and relay._barge.recoveries == 0

    asyncio.run(scenario())
