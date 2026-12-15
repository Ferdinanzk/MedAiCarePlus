"""Discard expired unheard GPT-Live sound during screening or a praise cut.

Only GPT-Live segments enter here; the relay's own lines and the help line do not.
"""

def drop(relay, segment) -> bool:
    """Re-arm the open patient turn without closing it; never retract audio already forwarded."""
    if segment is None or segment.released_at is not None or segment.dropped:
        return False
    segment.dropped = True
    segment.suppressed = True
    segment.queue.clear()
    # This sound never began forwarding, so it opens no attention follow-up.
    # A prior sound in the same group may already have begun forwarding:
    # retain that group's history, marked partial, instead of hiding all its words.
    # first_audio_ms is the send-start marker, not a physical playback receipt.
    metrics = relay._reply_metrics or {}
    mark = "suppressed" if metrics.get("first_audio_ms") is None else "cut"
    relay._reply_metrics = {**metrics, mark: True}
    patient = relay._patient
    if patient is not None and patient.reply_onset == segment.onset:
        patient.reply_onset = None
        relay._armed, relay._reply_due_at = True, patient.last
    return True
