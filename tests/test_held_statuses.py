"""The robot's held task statuses have one owner, including their SQL spelling."""

import re
from pathlib import Path


def test_held_statuses_have_one_owner():
    app = Path(__file__).resolve().parents[1] / "app"
    owner = app / "services" / "reachy_tasks.py"
    sequence = re.compile(r"['\"]leased['\"]\s*,\s*['\"]searching['\"]\s*,\s*['\"]in_progress['\"]")
    copies = []
    for path in sorted(app.rglob("*.py")):
        if path == owner:
            continue
        source = path.read_text(encoding="utf-8-sig")
        for match in sequence.finditer(source):
            line = source.count("\n", 0, match.start()) + 1
            copies.append(f"{path.relative_to(app)}:{line}")
    assert not copies, "Use reachy_tasks held/open status constants: " + ", ".join(copies)


def test_held_and_open_status_values_are_unchanged():
    from app.services.reachy_tasks import HELD_SQL, HELD_STATUSES, OPEN_STATUSES, _OPEN_SQL

    assert HELD_STATUSES == ("leased", "searching", "in_progress")
    assert HELD_SQL == "('leased','searching','in_progress')"
    assert OPEN_STATUSES == ("queued",) + HELD_STATUSES
    assert _OPEN_SQL == "('queued','leased','searching','in_progress')"
