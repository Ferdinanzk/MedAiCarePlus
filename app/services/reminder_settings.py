"""Notification reminder defaults shared by SQL readers and the settings page."""

REMINDER_DEFAULTS = {
    "remind_before_minutes": 5,
    "remind_after_minutes": 10,
    "remind_after_retries": 3,
}


REMIND_BEFORE_OFF = -1   # a saved remind_before_minutes: no reminder before the dose (0 is at its time)


def before_dose_due(minutes: int, seconds_left: float, late_after_seconds: float) -> bool:
    """Whether the reminder set `minutes` before a dose goes out now, `seconds_left` before it (negative: after it).

    0 goes in the dose's last minute: the job runs once a minute and 小慈 needs some seconds to come. A run that came
    too late still sends it, until the first overdue reminder takes over `late_after_seconds` after the dose."""
    if minutes == 0:
        return -late_after_seconds < seconds_left <= 60
    return 0 < seconds_left <= minutes * 60


def reminder_sql(column, alias=None):
    """Render a fallback for a known setting; alias is a caller-owned SQL identifier."""
    default = REMINDER_DEFAULTS[column]
    qualified = f"{alias}.{column}" if alias else column
    return f"COALESCE({qualified}, {default})"
