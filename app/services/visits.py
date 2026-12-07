"""The only code that sends 小慈 to the patient, for a dose or to talk.

Callers keep their own checks (consent, locks, overdose protection); the table says when the robot goes and how long
the visit stays useful. tests/test_visits.py fails when any other file in app/ queues a visit. Not here: a family call
(reachy_tasks.enqueue_family_call: at once, for as long as the caller waits), and calling 小慈 by name, or pressing for
the dose again, while a visit waits: it goes at once (api_device._wake_medicine, demo_medicine.begin).
"""

from datetime import timedelta
from typing import NamedTuple

from app.services.reminder_settings import REMINDER_DEFAULTS, reminder_sql
from app.services import schedule


class Visit(NamedTuple):
    task: str            # the robot task's reason
    after: int | str     # it goes after this many minutes (0: at once), or after the seconds in this setting
    useful: int | None   # it stays useful this many minutes from then on ...
    until: str | None    # ... and at least until the dose's last reminder is over, or the visit it follows expires
    joins: bool          # one visit with any other for the same dose time; False: always a visit of its own


MEAL_RETRY_MINUTES = 20
MEAL_RETRY_LIMIT = 3   # times a dose

VISITS = {
    # for a dose
    # the minute job, remind_before_minutes before the dose
    "dose_soon": Visit("upcoming", 0, None, "last reminder", True),
    # buttons on the dashboard: 'Use Reachy' and 'Demo dose'
    "use_reachy": Visit("manual", 0, 15, "last reminder", True),
    "demo_dose": Visit("manual", 0, 15, "last reminder", True),
    # the patient agrees in a chat to take it
    "agreed_in_chat": Visit("manual", 0, 15, "last reminder", True),

    # it comes back for the dose
    # the minute job, every remind_after_minutes after the dose, remind_after_retries times
    "dose_late": Visit("missed_retry", 0, None, "last reminder", True),
    # that job came, or the patient agreed, while 小慈 still chatted after the dose's visit: when the chat ends
    "after_chat": Visit("missed_retry", 0, None, "earlier visit", True),
    # the search found nobody (REACHY_DEMO_MODE only): remind_after_retries searches in all; then family hears and
    # 小慈 waits for a name call
    "nobody_found": Visit("upcoming", "medicine_retry_seconds", 15, "earlier visit", True),
    "name_call": Visit("manual", 0, 15, None, False),
    # family answers "not taken": join the held task or queue a new visit
    "family_said_no": Visit("missed_retry", 0, 15, "last reminder", True),
    # the patient has not eaten yet (only with the card's switch on), at most MEAL_RETRY_LIMIT times
    "not_eaten": Visit("missed_retry", MEAL_RETRY_MINUTES, 15, "last reminder", False),

    # to talk
    # 'Talk to Reachy now', a reminder the patient asked for, and 小慈 called by name with no medicine waiting
    "talk_now": Visit("checkin", 0, 15, None, False),
    "reminder": Visit("checkin", 0, 15, None, False),
    "wake_call": Visit("checkin", 0, 2, None, False),
}


def goes_at(why, now, seconds=None):
    """When the robot goes; `seconds` is the value of the setting the table names."""
    after = VISITS[why].after
    return now + (timedelta(seconds=seconds) if isinstance(after, str) else timedelta(minutes=after))


def last_reminder_over(slot, remind_after_minutes, remind_after_retries):
    return slot + timedelta(minutes=remind_after_minutes * (remind_after_retries + 1))


async def useful_until(conn, u_id, why, goes, slot=None, until=None):
    """When the visit expires; `until` is the table's moment when the caller knows it already."""
    visit = VISITS[why]
    if until is None and visit.until == "last reminder":
        row = await conn.fetchrow(
            f"SELECT {reminder_sql('remind_after_minutes')} AS after, {reminder_sql('remind_after_retries')} AS retries "
            "FROM notification_settings WHERE u_id = $1", u_id)
        until = last_reminder_over(slot, *((row["after"], row["retries"]) if row else (
            REMINDER_DEFAULTS["remind_after_minutes"], REMINDER_DEFAULTS["remind_after_retries"])))
    ends = [until] if until is not None else []
    if visit.useful is not None:
        ends.append(goes + timedelta(minutes=visit.useful))
    return max(ends)


async def send(conn, u_id, why, intk_ids=(), *, now=None, slot=None, seconds=None, until=None, detail=None):
    """Queue the visit in the caller's transaction; the task's id, or None without a paired robot or its consent.

    `slot` is the doses' 5-minute slot. Raises schedule.DoseRefused when overdose protection refuses a dose at the
    moment the robot goes.
    """
    from app.services import reachy_tasks   # here, not at the top: reachy_tasks sends visits too
    visit = VISITS[why]
    goes = goes_at(why, now or schedule.current_time(), seconds)
    expires_at = await useful_until(conn, u_id, why, goes, slot, until)
    return await reachy_tasks.enqueue_reachy_task(
        conn, u_id, slot if visit.joins else goes, list(intk_ids), visit.task, expires_at, at=goes,
        not_before=goes if visit.after else None, detail=detail)
