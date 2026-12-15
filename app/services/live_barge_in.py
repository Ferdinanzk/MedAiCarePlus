"""Reply preservation, interruption and bounded recovery; no upstream cancel API.

Only an onset accepted by the existing energy/attention gates calls accepted().
The negotiated robot supplies echo-cleaned PCM and ongoing VAD state. Older
robots retain their echo guard, but no longer discard an unheard reply.
"""
import logging

FEATURE = "barge_in"
TURN_QUIET_SECONDS = 1.2  # quiet before the wait for a cut reply's replacement starts (recover)
STATE_LEASE_SECONDS = 1.0  # four missed 250 ms state reports
RECOVERY_SECONDS = 8.0  # the audit's long-silence boundary; requires live validation
log = logging.getLogger(__name__)


class ReplyInterruption:
    def __init__(self):
        self.last_voice = float("-inf")
        self.speaking = False
        self.accepting = False
        self.owed = False
        self.requested_at = None
        self.separated = False
        self._generation = object()  # accepted speech invalidates work waiting on the robot connection
        self._flush_pending = 0      # new unheard audio must not overtake any earlier playback flush
        self.cuts = 0         # released replies cut by accepted patient speech (conversation.live barge_in)
        self.recoveries = 0   # cut replies GPT-Live never replaced: the repeat line was said

    def begin(self):
        self.accepting = False

    def new_stretch(self):
        """A new session has its own answer; keep the accepted onset's VAD state."""
        self._generation = object()
        self.answered()
        self.separated = False

    def enabled(self, relay):
        return FEATURE in relay._features

    def clean_microphone(self, relay, now):
        """Only GPT-Live playback loses its blanket echo veto, never say lines."""
        return self.enabled(relay) and now >= relay._speaking_until

    def microphone_echo(self, relay, now):
        return False if self.clean_microphone(relay, now) else relay._reachy_audible(now)

    def state(self, relay, message, now):
        if not self.enabled(relay) or not isinstance(message.get("speaking"), bool):
            return
        speaking = message["speaking"]
        if self.accepting and relay._gate_open():
            # The false edge records the end, rather than the last heartbeat.
            self.last_voice = now
            self.speaking = speaking
            relay._last_patient_at = relay._speech_at = now
        if not speaking:
            self.accepting = False

    def waiting(self, now):
        return (self.speaking and now - self.last_voice < STATE_LEASE_SECONDS
                or now - self.last_voice < TURN_QUIET_SECONDS)

    async def accepted(self, relay, now):
        self._generation = object()
        self.last_voice, self.speaking, self.accepting = now, True, True
        self.requested_at = None
        segment = relay._segment
        # The downlink can already play an answer while the startup microphone
        # backlog is still draining. Audible replies are interruptible then too.
        if (not self.enabled(relay) or relay._phase not in {"starting", "running"}
                or now < relay._speaking_until or relay._voice_held()):
            return
        if segment is not None and (segment.suppressed or segment.confirming):
            return
        if segment is not None and segment.released_at is None and not relay._robot_playing:
            return  # keep every unheard frame: it plays once its safety hold is over
        if segment is None and not relay._robot_playing:
            return
        if segment is not None and segment.released_at is not None:
            segment.suppressed = True
            segment.interrupted = True
            segment.queue.clear()
        # An unheard continuation can coexist with earlier sound buffered on the
        # robot. Flush that playback, but preserve the continuation.
        relay._reply_metrics = {**(relay._reply_metrics or {}), "cut": True}
        self.owed = True
        self.cuts += 1
        self.separated = False
        if segment is None or segment.released_at is not None:
            relay._armed = True  # an unheard continuation is already the pending answer
        self._flush_pending += 1
        try:
            await relay._to_robot({"type": "flush", "reason": FEATURE})
        finally:
            self._flush_pending -= 1
        log.info("live chat %s: GPT-Live reply cut on accepted patient speech", relay.conversation_id)

    def holding(self, segment):
        # Only a playback flush on its way to the robot goes before an unheard reply. A reply never waits for
        # quiet (the owner's decision, 13 Dec 2026): people talking near the robot had held one for 30 s.
        return segment.released_at is None and not segment.suppressed and self._flush_pending > 0

    def checkpoint(self):
        """Identify the accepted speech an outgoing answer belongs to, before an await."""
        return self._generation

    def answered(self, checkpoint=None):
        """A completed send cannot settle a newer accepted onset's recovery."""
        if checkpoint is None or checkpoint is self._generation:
            self.owed, self.requested_at = False, None

    def keeps_group(self, segment):
        return segment is not None and segment.interrupted

    async def separate(self, relay):
        """Keep the cut turn and replacement's metrics apart, including text before audio."""
        if self.owed and not self.separated and relay._segment is None:
            self.separated = True
            await relay._close_reachy(close_patient=False)

    def _can_recover(self, relay, now):
        return self.owed and not (self._flush_pending > 0 or self.waiting(now) or relay.outcome is not None
                or relay._voice_held() or relay._phase != "running"
                or not relay._gate_open() or now < relay._speaking_until
                or relay._robot_playing or relay._answer_due(now) or relay._goodbye)

    def _recovery_due(self, relay, now):
        return (self._can_recover(relay, now) and self.requested_at is not None
                and now - self.requested_at >= RECOVERY_SECONDS)

    async def recover(self, relay, now):
        if not self._can_recover(relay, now):
            return
        if self.requested_at is None:
            self.requested_at = now
            return
        if not self._recovery_due(relay, now):
            return
        # GPT-Live already hears the new input. Commentary is spoken content,
        # not an instruction to regenerate a response, so do not inject a note.
        # The robot asks again in its own voice and the live chat goes on: the patient's
        # answer reaches GPT-Live as any speech does (no fallback to the slower text chat).
        checkpoint = self.checkpoint()
        sent = await relay.say_repeat(when=lambda: checkpoint is self._generation
                                      and self._recovery_due(relay, relay.clock()))
        if not sent:
            return
        self.recoveries += 1
        log.info("live chat %s: a cut reply was never replaced; asked the patient to say it again",
                 relay.conversation_id)
        self.answered(checkpoint)
