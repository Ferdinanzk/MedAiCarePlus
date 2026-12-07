"""Notification reminder defaults shared by SQL readers and the settings page."""

REMINDER_DEFAULTS = {
    "remind_before_minutes": 5,
    "remind_after_minutes": 10,
    "remind_after_retries": 3,
}


def reminder_sql(column, alias=None):
    """Render a fallback for a known setting; alias is a caller-owned SQL identifier."""
    default = REMINDER_DEFAULTS[column]
    qualified = f"{alias}.{column}" if alias else column
    return f"COALESCE({qualified}, {default})"
