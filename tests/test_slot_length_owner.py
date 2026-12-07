"""Pin the shared length without unifying the two different grouping rules."""

import datetime
from pathlib import Path
import re


APP = Path(__file__).resolve().parents[1] / "app"


def test_slot_buckets_and_anchor_window_are_unchanged():
    from app.jobs import missed_dose_job
    from app.services import dose_status, schedule

    assert schedule.SLOT_MINUTES == 5
    assert missed_dose_job.SLOT_WINDOW_MINUTES == schedule.SLOT_MINUTES
    assert dose_status.SLOT_WINDOW == datetime.timedelta(minutes=schedule.SLOT_MINUTES)
    times = [datetime.datetime(2026, 12, 6, 8, minute, tzinfo=datetime.timezone.utc)
             for minute in (0, 4, 5, 6)]
    assert [missed_dose_job._slot_key(at).minute for at in times] == [0, 0, 5, 5]
    rows = [{"intk_id": i, "intake_time_stamp": at} for i, at in enumerate(times)]
    assert dose_status.slot_of(rows, times[-1]) == [1, 2, 3]
    # Exactly five minutes from the 08:06 anchor stays outside the strict window.
    rows.insert(1, {"intk_id": 99, "intake_time_stamp": times[0].replace(minute=1)})
    assert dose_status.slot_of(rows, times[-1]) == [1, 2, 3]


def test_slot_length_has_one_owner():
    # These exact existing expressions are different rules, not dose slot lengths.
    exceptions = {
        ("jobs/scheduler.py", "IntervalTrigger(minutes=5),"),
        ("routers/api_medications.py", "recent_cutoff = now - datetime.timedelta(minutes=5)"),
    }
    seen = set()
    literal = re.compile(r"\bminutes\s*=\s*5(?:\.0)?\b|"
                         r"\b\w*SLOT\w*\s*(?::[^=\n]+)?=\s*5(?:\.0)?\b", re.IGNORECASE)
    copies = []
    for path in APP.rglob("*.py"):
        relative = path.relative_to(APP).as_posix()
        if relative == "services/schedule.py":
            continue
        source = path.read_text(encoding="utf-8-sig")
        for match in literal.finditer(source):
            line = source[source.rfind("\n", 0, match.start()) + 1:].splitlines()[0]
            exception = (relative, line.strip())
            if exception in exceptions and exception not in seen:
                seen.add(exception)
                continue
            copies.append(f"{relative}:{source.count(chr(10), 0, match.start()) + 1}")
    assert not copies, f"Use schedule.SLOT_MINUTES: {copies}"
