"""小慈's little reactions to side talk (plan of 15 Nov 2026).

While people near 小慈 talk to each other (the attention gate says side talk, services/attention.py), the server's
listener transcribes what they say in memory (services/side_talk.py). Overhear turns those utterances into a short
silent movement on the robot (robot app 0.15.1 `react`: giggle, bob, perk, sway; `soften` for sad talk), as the HRI
literature on peripheral robots suggests (Kip1, Hoffman et al. HRI 2015: a robot that reacted only to the sound of a
couple's talk was rated more human-like and did not distract them):

- what it reacts to: laughter (SenseVoice's Laughter event), happy talk (its HAPPY tag, or affect.detect's lexicon on
  the words), sad talk only with `soften`. Never to loudness or anger (older adults speak loudly; an argument gets no
  cowering), never to worry.
- contingent, not decorative: one reaction per utterance at most, REACT_DELAY_SECONDS after the transcript came, so it
  follows what happened; constant motion at home feels invasive (Arias et al. 2020), hence REACT_GAP_SECONDS between
  reactions and REACT_MAX_PER_HOUR.
- varied: the variant rotates and never repeats twice in a row (novelty wears off).

The words are only read here: never stored, logged or sent anywhere. The relay decides when a due reaction may go
(not while 小慈 speaks, during a safety hold, after a risk, or with nobody in view).
"""

import collections
import random

from app.services import affect

REACT_GAP_SECONDS = 45.0           # at least this long between two reactions
REACT_MAX_PER_HOUR = 6
REACT_DELAY_SECONDS = (0.3, 0.8)   # after the utterance's transcript came (it already lags the speech by ~0.6 s)
FOOTING_AFTER_SECONDS = 3.0        # side talk this long: the bystander posture
VARIANTS = {"laugh": ("giggle", "bob", "perk"), "happy": ("perk", "sway", "bob"), "sad": ("soften",)}


def kind_of(segment: dict) -> str | None:
    """What an utterance gives to react to: "laugh", "happy", "sad" or None."""
    event = str(segment.get("event") or "").lower()
    emotion = str(segment.get("emotion") or "").upper()
    words = affect.detect(str(segment.get("text") or ""))
    if "laugh" in event:
        return "laugh"
    if emotion == "SAD" or words == "sad":
        return "sad"
    if emotion == "HAPPY" or words == "happy":
        return "happy"
    return None


class Overhear:
    """The reactions of one chat: on_segment() reads an utterance of side talk, due() gives the reaction whose time
    has come (once), counts what was sent, and summary() the numbers for conversation.live."""

    def __init__(self, rng: random.Random | None = None):
        self.rng = rng or random.Random()
        self.pending: dict | None = None
        self.sent: collections.deque = collections.deque()   # when each reaction went to the robot
        self.last_variant: str | None = None
        self.counts: collections.Counter = collections.Counter()

    def allowed(self, now: float) -> bool:
        while self.sent and now - self.sent[0] > 3600:
            self.sent.popleft()
        return (not self.sent or now - self.sent[-1] >= REACT_GAP_SECONDS) and len(self.sent) < REACT_MAX_PER_HOUR

    def on_segment(self, segment: dict, now: float) -> str | None:
        """An utterance of side talk was transcribed: its reaction is due shortly when it gives one and the caps
        allow it. Returns the kind (for the log), else None."""
        kind = kind_of(segment)
        if kind is None or self.pending is not None or not self.allowed(now):
            return None
        choices = [variant for variant in VARIANTS[kind] if variant != self.last_variant] or list(VARIANTS[kind])
        self.pending = {"kind": kind, "variant": self.rng.choice(choices),
                        "due": now + self.rng.uniform(*REACT_DELAY_SECONDS)}
        return kind

    def due(self, now: float) -> dict | None:
        """The reaction whose time has come, once; the caller sends it (sent()) or drops it."""
        if self.pending is None or now < self.pending["due"]:
            return None
        pending, self.pending = self.pending, None
        return pending

    def mark_sent(self, reaction: dict, now: float) -> None:
        self.sent.append(now)
        self.last_variant = reaction["variant"]
        self.counts[reaction["kind"]] += 1

    def summary(self) -> dict:
        return dict(self.counts)
