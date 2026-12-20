"""The only code that changes the status of an existing medicine dose (intake.intake_stats).

Callers lock the dose, check overdose protection and move the stock; the table says which change is allowed from which
status. tests/test_dose_state.py fails when any other file in app/ writes the status.
"""

# taken_notified is cleared with every record or undo: a dose taken again is reported to family again
# (taken_confirmation_job only reports rows not yet notified).
_NOT_TAKEN = ("actual_intake_time = NULL, units_taken = NULL, detection_method = NULL, detection_confidence = NULL, "
              "taken_notified = FALSE")

# why: (from one of these statuses, to one of these, other columns that change with it)
MOVES = {
    # the last reminder passed (missed_dose_job); silently when family already heard that nobody was found
    "missed": (("pending",), ("missed",), "notify_stats = 'sent'"),
    "missed_silently": (("pending",), ("missed",), ""),
    # family is asked on LINE; they say "taken", or the dose goes back (not taken, no answer, or a refused second dose)
    "family_asked": (("pending", "missed"), ("pending_confirmation",), ""),
    "family_said_taken": (("pending_confirmation",), ("taken",),
                          "detection_method = 'caregiver_confirmed', detection_confidence = NULL, "
                          "taken_notified = FALSE"),
    "family_gave_back": (("pending_confirmation",), ("pending", "missed"), ""),
    # the camera session records the dose; "that was wrong" takes it back
    "camera_saw_it": (("pending", "missed"), ("taken",), "actual_intake_time = NOW(), taken_notified = FALSE"),
    "camera_undone": (("taken",), ("pending", "missed"), _NOT_TAKEN + ", emot_id = NULL"),
    # a button on the dashboard; never while family is being asked
    "by_hand_taken": (("pending", "missed", "skipped"), ("taken",),
                      "actual_intake_time = NOW(), detection_confidence = NULL, taken_notified = FALSE"),
    # ... a skip only for a dose that is still open: a page with an old list must not turn "taken" into "skipped" and put
    # the pill back (20 Dec 2026). A record is taken back to open, by the way that asks first.
    "by_hand_skipped": (("pending", "missed"), ("skipped",), _NOT_TAKEN),
    "by_hand_not_taken": (("pending", "missed", "skipped", "taken"), ("pending", "missed"), _NOT_TAKEN),
    # the patient calls the robot by name after a visit that found nobody
    "name_call": (("pending", "missed", "skipped"), ("pending",), ""),
    "demo_reset": (("taken", "pending_confirmation", "skipped", "missed"), ("pending",),
                   _NOT_TAKEN + ", emot_id = NULL"),
}


async def move(conn, u_id, intk_ids, why, to=None, *, only_if="TRUE", **recorded) -> list[int]:
    """Change this patient's doses that are in a status the table allows; returns the ids it changed.

    `to` is needed only when the table has several targets. `only_if` (SQL about the row) and the names in `recorded`
    (further columns with their values) come from the code, never from a user.
    """
    before, targets, columns = MOVES[why]
    if to is None and len(targets) == 1:
        to = targets[0]
    if to not in targets:
        raise ValueError(f"{why} cannot make a dose {to}")
    changes = [f"intake_stats = '{to}'", *filter(None, [columns]), *(f"{c} = ${n}" for n, c in enumerate(recorded, 3))]
    rows = await conn.fetch(
        f"UPDATE intake SET {', '.join(changes)} WHERE intk_id = ANY($1::int[]) AND u_id = $2 "
        f"AND intake_stats IN ({', '.join(map(repr, before))}) AND ({only_if}) RETURNING intk_id",
        intk_ids, u_id, *recorded.values())
    return [row["intk_id"] for row in rows]
