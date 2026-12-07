"""SQL spelling and ownership for today's doses of active medicines."""

import ast
from pathlib import Path
import re

from app.services import schedule


ROOT = Path(__file__).resolve().parents[1]


def test_today_dose_sql_keeps_its_exact_text():
    # Evaluate only these SQL assignments, avoiding the tool registry's service imports.
    cases = (
        ("dose_status.py", "TODAY_SQL",
         "SELECT i.intk_id, i.intake_time_stamp FROM intake i JOIN medication m ON m.med_id = i.med_id "
         "WHERE i.u_id = $1 "),
        ("tool_registry.py", "SCHEDULE_SQL",
         "SELECT i.intk_id, i.med_id, m.med_name, i.intake_stats, i.intake_time_stamp, i.actual_intake_time "
         "FROM intake i JOIN medication m ON m.med_id = i.med_id WHERE i.u_id = $1 "),
    )
    for filename, name, prefix in cases:
        path = ROOT / "app/services" / filename
        tree = ast.parse(path.read_text(encoding="utf-8-sig"))
        value = next(node.value for node in tree.body if isinstance(node, ast.Assign)
                     and any(isinstance(target, ast.Name) and target.id == name for target in node.targets))
        sql = eval(compile(ast.Expression(value), str(path), "eval"), {"schedule": schedule})
        assert sql == (
            prefix + "AND COALESCE(m.is_active, TRUE) "
            "AND (i.intake_time_stamp AT TIME ZONE $3::text)::date = "
            "($2::timestamptz AT TIME ZONE $3::text)::date "
            "ORDER BY i.intake_time_stamp, i.intk_id"
        )


def test_local_day_sql_accepts_other_aliases_and_parameters():
    assert schedule.same_local_day_sql("dose", "$4", "$5") == (
        "(dose.intake_time_stamp AT TIME ZONE $5::text)::date = "
        "($4::timestamptz AT TIME ZONE $5::text)::date"
    )
    assert schedule.active_medicine_sql("medicine") == "COALESCE(medicine.is_active, TRUE)"


def test_same_local_day_sql_has_one_owner():
    """Catch inline SQL even when split across literals or using other bind numbers."""
    owner = ROOT / "app/services/schedule.py"
    parameter = r"(?:\$\d+|\{[^{}]+\})"
    comparison = re.compile(
        r"intake_time_stampATTIMEZONE" + parameter + r"::text\)::date=\("
        + parameter + r"::timestamptzATTIMEZONE" + parameter + r"::text\)::date",
        re.IGNORECASE,
    )
    duplicates = []
    for path in sorted((ROOT / "app").rglob("*.py")):
        if path == owner:
            continue
        source = path.read_text(encoding="utf-8-sig")
        # Ignore Python literal boundaries and SQL whitespace, not the SQL's meaning.
        compact = re.sub(r"[\s\'\"]", "", source)
        if comparison.search(compact):
            duplicates.append(str(path.relative_to(ROOT)))
    assert not duplicates, "Use schedule.same_local_day_sql instead: " + ", ".join(duplicates)
