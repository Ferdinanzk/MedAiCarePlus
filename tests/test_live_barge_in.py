"""Barge-in owner and relay integration. Server suite is run by Claude in Docker."""
import ast
import asyncio
from collections import deque
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.services import live_barge_in as policy


def fake(*, released=None, enabled=True):
    sent, notes, endings = [], [], []
    global repeats
    repeats = []
    async def send(message):
        sent.append(message)
    async def note(message):
        notes.append(message)
    async def say_repeat(*, when=None):
        repeats.append(1)
        return True  # serialization and the predicate are exercised by the real-relay race tests
    async def close(*, close_patient=True):
        assert not close_patient  # splitting the cut reply must not split patient risk screening
        relay._reachy = None
        relay._reply_metrics = None
    segment = SimpleNamespace(released_at=released, suppressed=False, confirming=False,
                              interrupted=False, hold_seconds=1.2, queue=deque([b'audio']))
    relay = SimpleNamespace(_features={policy.FEATURE} if enabled else set(), _speaking_until=0,
        _segment=segment, _robot_playing=False, _reply_metrics={}, _armed=False,
        _to_robot=send, _gate_open=lambda: True, outcome=None, _voice_held=lambda: False,
        _phase='running', _answer_due=lambda now: False, client=SimpleNamespace(commentary=note),
        conversation_id='test', _goodbye=False,
        language='en', _with_clip=lambda message, *args: message,
        _finish=lambda *args: endings.append(args), _reachy=object(), _close_reachy=close,
        say_repeat=say_repeat)
    return relay, sent, notes, endings


def test_an_unheard_reply_is_kept_and_never_waits_for_quiet():
    """13 Dec 2026: people talking near the robot held a reply for 30 s. The owner wanted that wait gone."""
    async def scenario():
        owner = policy.ReplyInterruption()
        relay, sent, _, _ = fake()
        await owner.accepted(relay, 1)
        owner.state(relay, {'speaking': True}, 3)
        assert owner.waiting(3) and not owner.holding(relay._segment)
        assert relay._segment.queue and not relay._segment.suppressed
        assert not sent and not owner.owed
    asyncio.run(scenario())


def test_cut_flushes_then_asks_again_and_stays_live_without_an_upstream_note():
    async def scenario():
        owner = policy.ReplyInterruption()
        relay, sent, notes, endings = fake(released=0)
        await owner.accepted(relay, 1)
        assert sent == [{'type': 'flush', 'reason': policy.FEATURE}]
        assert relay._segment.interrupted and relay._segment.suppressed and not relay._segment.queue
        assert relay._reply_metrics['cut'] and 'suppressed' not in relay._reply_metrics
        owner.state(relay, {'speaking': False}, 2)
        relay._segment = None
        now = 2 + policy.TURN_QUIET_SECONDS + .01
        await owner.recover(relay, now)
        await owner.recover(relay, now + .01)
        assert notes == [] and not endings
        await owner.recover(relay, now + policy.RECOVERY_SECONDS + .01)
        assert repeats == [1] and not endings   # the repeat line, and the live chat goes on
        assert owner.cuts == 1 and owner.recoveries == 1 and not owner.owed
        await owner.recover(relay, now + 2 * policy.RECOVERY_SECONDS + .01)
        assert repeats == [1]                   # once per cut reply
        assert notes == []  # commentary speaks its content; it is not a response request
    asyncio.run(scenario())


def test_new_answer_clears_recovery_and_has_its_own_metrics():
    async def scenario():
        owner = policy.ReplyInterruption()
        relay, _, notes, endings = fake(released=0)
        await owner.accepted(relay, 1)
        assert owner.keeps_group(relay._segment)
        relay._segment = None
        await owner.separate(relay)
        assert relay._reachy is None and relay._reply_metrics is None
        replacement = relay._reachy = object()
        await owner.separate(relay)  # audio after the new transcript must not close it
        assert relay._reachy is replacement
        owner.answered()
        await owner.recover(relay, 100)
        assert not notes and not endings
    asyncio.run(scenario())


def test_protected_lines_legacy_clients_rejected_state_and_safety():
    async def scenario():
        for enabled, protected in ((False, False), (True, True)):
            owner = policy.ReplyInterruption()
            relay, sent, _, _ = fake(released=0, enabled=enabled)
            relay._speaking_until = 10 if protected else 0
            await owner.accepted(relay, 1)
            assert not sent and not relay._segment.interrupted
            assert not owner.clean_microphone(relay, 1)
        owner = policy.ReplyInterruption()
        relay, sent, notes, _ = fake(released=0)
        owner.state(relay, {'speaking': True}, 1)  # no accepted onset
        assert not owner.waiting(1)
        await owner.accepted(relay, 2)
        relay._segment = None
        for blocker in ('_voice_held', '_answer_due'):
            setattr(relay, blocker, lambda *args: True)
            await owner.recover(relay, 100)
            assert not notes
            setattr(relay, blocker, lambda *args: False)
        relay._gate_open = lambda: False
        await owner.recover(relay, 100)
        assert not notes
    asyncio.run(scenario())


def test_missing_state_updates_and_unending_cut_audio_have_bounds():
    async def scenario():
        owner = policy.ReplyInterruption()
        relay, sent, notes, endings = fake(released=0)
        await owner.accepted(relay, 1)
        assert not owner.waiting(1 + max(policy.STATE_LEASE_SECONDS, policy.TURN_QUIET_SECONDS) + .01)
        quiet = 1 + max(policy.STATE_LEASE_SECONDS, policy.TURN_QUIET_SECONDS) + .01
        await owner.recover(relay, quiet)
        await owner.recover(relay, quiet + policy.RECOVERY_SECONDS + .01)
        assert not notes and not endings and repeats == [1]   # asked again; the live chat goes on
    asyncio.run(scenario())


def test_starting_stretch_keeps_speech_state_but_forgets_old_recovery():
    async def scenario():
        owner = policy.ReplyInterruption()
        relay, sent, notes, endings = fake(released=0)
        relay._phase = 'starting'
        relay._segment = None  # this new session has not produced any audio yet
        await owner.accepted(relay, 1)
        owner.owed = True
        owner.new_stretch()
        owner.state(relay, {'speaking': True}, 20)
        assert owner.waiting(20) and relay._last_patient_at == 20
        assert not owner.owed and not sent
        owner.begin()  # next onset is rejected: its state cannot extend this lease
        owner.state(relay, {'speaking': True}, 30)
        assert not owner.waiting(30) and relay._last_patient_at == 20
        assert not notes and not endings
    asyncio.run(scenario())


def test_goodbye_and_safety_outrank_recovery_and_replacement_clears_it():
    async def scenario():
        owner = policy.ReplyInterruption()
        relay, _, notes, endings = fake(released=0)
        await owner.accepted(relay, 1)
        relay._segment = None
        await owner.recover(relay, 3)
        relay._goodbye = True
        await owner.recover(relay, 30)
        assert not endings
        relay._goodbye = False
        relay._voice_held = lambda: True
        await owner.recover(relay, 31)
        assert not endings
        owner.answered()
        relay._voice_held = lambda: False
        await owner.recover(relay, 32)
        assert not notes and not endings
    asyncio.run(scenario())


def _assert_barge_owner(sources):
    owner = 'app/services/live_barge_in.py'
    for path, source in sources:
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if (isinstance(node, ast.Attribute)
                    and node.attr in {'interrupted', 'requested_at', 'owed', '_generation', '_flush_pending'}):
                assert path == owner, f'second interruption owner: {path}'


def test_barge_in_has_one_owner():
    root = Path(__file__).resolve().parents[1]
    sources = [(path.relative_to(root).as_posix(), path.read_text(encoding='utf-8-sig'))
               for path in (root / 'app').rglob('*.py')]
    _assert_barge_owner(sources)
    for path in (root / 'app').rglob('*.py'):
        tree = ast.parse(path.read_text(encoding='utf-8-sig'))
        for node in ast.walk(tree):
            # The repeat line is built in one place (LiveRelay.say_repeat); others call it.
            if (isinstance(node, ast.Name) and node.id == 'REPEAT_LINES' and isinstance(node.ctx, ast.Load)
                    and path.name != 'voice_lines.py'):
                parents = [f for f in ast.walk(tree) if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef))
                           and f.lineno <= node.lineno <= f.end_lineno]
                assert path.name == 'live_session.py' and [f.name for f in parents] == ['say_repeat'], \
                    f'second repeat-line builder: {path}:{node.lineno}'
    tree = ast.parse((root / 'app/services/live_session.py').read_text(encoding='utf-8'))
    functions = {n.name: n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    for method, call in (('_on_speech', 'accepted'), ('_drain', 'holding'), ('_tick', 'recover'),
                         ('_hear', 'microphone_echo'), ('_attend', 'microphone_echo'), ('_on_robot_message', 'state')):
        assert f'_barge.{call}' in ast.unparse(functions[method])


@pytest.mark.parametrize('duplicate', [
    'relay._barge._generation = object()',
    'relay._barge._flush_pending += 1',
    'relay._barge.owed = False',
    'relay._barge.requested_at = now',
    'segment.interrupted = True',
])
def test_barge_owner_guard_rejects_a_duplicate(duplicate):
    with pytest.raises(AssertionError, match='second interruption owner'):
        _assert_barge_owner([('app/services/duplicate.py', f'def other(relay, segment, now):\n    {duplicate}\n')])
