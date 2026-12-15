"""Own when a mood instruction can reach GPT-Live without cutting off its answer."""


def must_wait(relay, source: str | None = None, *, at_onset: bool = False,
              before_input: bool = False, suppressed: bool = False) -> bool:
    """Supply source for a new note; omit it when releasing an already held note.

    Transcripts lag speech, so new words notes always wait. Real accepted onsets and
    a face read before a stretch's input sender starts are safe opportunities.
    An unheard reply ending is not a release opportunity, even without an owed answer.
    Risk, screening and session validity remain the callers' existing checks.
    """
    if source == "words" or suppressed:
        return True
    if at_onset or (before_input and source == "face"):
        return False
    return relay._segment is not None or relay._armed or relay._robot_playing
