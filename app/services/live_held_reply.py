"""Drop an unheard GPT-Live reply, shared by screening expiry and accepted patient speech.

The relay keeps a resumed-over segment until its sound ends, so trailing frames cannot become a new reply.
Only GPT-Live segments enter here; the relay's own lines and the help line do not.
"""

import logging

log = logging.getLogger(__name__)


def drop(relay, segment, *, resumed: bool = False) -> bool:
    """Re-arm the open patient turn without closing it; never retract audio already forwarded."""
    if segment is None or segment.released_at is not None or segment.dropped:
        return False
    if resumed and (not segment.held or segment.suppressed or segment.hold_seconds == 0.0):
        return False
    segment.dropped = True
    segment.queue.clear()
    patient = relay._patient
    if patient is not None and patient.reply_onset == segment.onset:
        patient.reply_onset = None
        relay._armed, relay._reply_due_at = True, patient.last
    elif resumed:
        relay._armed = True   # its patient group may already have closed at the normal transcript gap
    if resumed:
        segment.suppressed, segment.confirming = True, False
        relay._reply_metrics = {**(relay._reply_metrics or {}), "cut": True, "suppressed": True}
        relay._held_dropped += 1
        log.info("live chat %s: held GPT-Live reply dropped on patient speech", relay.conversation_id)
    return True
