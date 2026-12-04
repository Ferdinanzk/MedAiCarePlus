"""小慈's little reactions to side talk (services/overhear.py): what an utterance gives to react to (laughter, happy
talk, sad talk; never loudness or anger), the caps (one at a time, REACT_GAP_SECONDS apart, REACT_MAX_PER_HOUR), the
delay after the transcript, and variants that never repeat twice in a row."""

import random

import pytest

from app.services import overhear
from app.services.overhear import Overhear


def _segment(text="", emotion="NEUTRAL", event="Speech"):
    return {"text": text, "emotion": emotion, "event": event, "start": 0.0, "end": 1.0, "side": True}


@pytest.mark.parametrize("segment, kind", [
    (_segment("哈哈哈", event="Laughter"), "laugh"),
    (_segment("妈妈今天很开心", emotion="HAPPY"), "happy"),
    (_segment("我們今天好開心"), "happy"),                       # the lexicon, when the tag says nothing
    (_segment("唉，好難過", emotion="SAD"), "sad"),
    (_segment("我們等一下去吃飯"), None),
    (_segment("你為什麼這樣！", emotion="ANGRY"), None),            # an argument gets no reaction
    (_segment("我好擔心", emotion="NEUTRAL"), None),                  # nor worry
])
def test_what_an_utterance_gives_to_react_to(segment, kind):
    assert overhear.kind_of(segment) == kind


def test_a_reaction_is_due_after_a_short_delay_and_only_once():
    ear = Overhear(random.Random(1))
    assert ear.on_segment(_segment("哈哈", event="Laughter"), 100.0) == "laugh"
    pending = ear.pending
    low, high = overhear.REACT_DELAY_SECONDS
    assert 100.0 + low <= pending["due"] <= 100.0 + high and pending["variant"] in overhear.VARIANTS["laugh"]
    assert ear.due(100.0) is None
    assert ear.due(101.0) == pending and ear.due(101.0) is None


def test_reactions_are_capped_and_never_repeat_the_same_variant_twice_in_a_row():
    ear = Overhear(random.Random(7))
    now, variants = 0.0, []
    for _ in range(20):
        now += 10.0
        if ear.on_segment(_segment(emotion="HAPPY"), now):
            reaction = ear.due(now + 1.0)
            ear.mark_sent(reaction, now + 1.0)
            variants.append((now, reaction["variant"]))
    times = [at for at, _ in variants]
    assert all(later - earlier >= overhear.REACT_GAP_SECONDS for earlier, later in zip(times, times[1:]))
    assert all(a != b for (_, a), (_, b) in zip(variants, variants[1:]))
    ear = Overhear(random.Random(3))
    for hour_step in range(10):
        at = hour_step * (overhear.REACT_GAP_SECONDS + 1)
        if ear.on_segment(_segment(emotion="HAPPY"), at):
            ear.mark_sent(ear.due(at + 1.0), at + 1.0)
    assert len(ear.sent) == overhear.REACT_MAX_PER_HOUR
    assert ear.summary() == {"happy": overhear.REACT_MAX_PER_HOUR}


def test_one_reaction_waits_at_a_time():
    ear = Overhear(random.Random(2))
    assert ear.on_segment(_segment(event="Laughter"), 10.0) == "laugh"
    assert ear.on_segment(_segment(emotion="HAPPY"), 10.1) is None
