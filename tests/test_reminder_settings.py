"""Pin the reminder defaults and prevent another owner in app/."""
import ast
from pathlib import Path
import re

import pytest

from app.services.reminder_settings import REMIND_BEFORE_OFF, REMINDER_DEFAULTS, before_dose_due, reminder_sql


def test_reminder_default_values():
    assert REMINDER_DEFAULTS == {
        "remind_before_minutes": 5,
        "remind_after_minutes": 10,
        "remind_after_retries": 3,
    }


@pytest.mark.parametrize("column, default", REMINDER_DEFAULTS.items())
@pytest.mark.parametrize("alias", [None, "ns"])
def test_reminder_sql_preserves_text(column, default, alias):
    qualified = f"{alias}.{column}" if alias else column
    assert reminder_sql(column, alias) == f"COALESCE({qualified}, {default})"


def test_reminder_sql_requires_known_setting():
    with pytest.raises(KeyError):
        reminder_sql("notify_family_on_missed")


@pytest.mark.parametrize("minutes, seconds_left, due", [
    (5, 301, False), (5, 300, True), (5, 1, True), (5, 0, False), (5, -30, False),
    (0, 61, False), (0, 60, True), (0, 0, True), (0, -599, True), (0, -600, False),   # 0: the overdue one from then on
    (REMIND_BEFORE_OFF, 30, False), (REMIND_BEFORE_OFF, 0, False), (REMIND_BEFORE_OFF, -30, False),
])
def test_when_the_reminder_before_a_dose_goes_out(minutes, seconds_left, due):
    assert before_dose_due(minutes, seconds_left, late_after_seconds=600) is due


def test_reminder_defaults_have_one_owner():
    root = Path(__file__).resolve().parents[1]
    owner = root / "app/services/reminder_settings.py"
    sql_default = re.compile(
        r"\bCOALESCE\s*\(\s*(?:[\w\"]+\s*\.\s*)?\"?"
        r"remind_(?:before|after)_(?:minutes|retries)\"?\s*,\s*[+-]?\d+(?:\.\d+)?\s*\)",
        re.IGNORECASE,
    )

    def setting(node):
        if isinstance(node, ast.Constant):
            return isinstance(node.value, str) and node.value in REMINDER_DEFAULTS
        if isinstance(node, ast.Name):
            return node.id in REMINDER_DEFAULTS
        if isinstance(node, ast.Attribute):
            return node.attr in REMINDER_DEFAULTS
        if isinstance(node, ast.Subscript):
            return setting(node.slice)
        return False

    def number(node):
        if isinstance(node, ast.UnaryOp):
            return number(node.operand)
        return isinstance(node, ast.Constant) and type(node.value) in (int, float)

    offenders = []
    for path in sorted((root / "app").rglob("*.py")):
        if path == owner:
            continue
        source = path.read_text(encoding="utf-8-sig")
        # Raw text also catches SQL inside an f-string; AST strings catch joined literals.
        for match in sql_default.finditer(source):
            offenders.append(f"{path.relative_to(root)}:{source.count(chr(10), 0, match.start()) + 1}")
        for node in ast.walk(ast.parse(source)):
            duplicate = False
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                duplicate = bool(sql_default.search(node.value))
            elif isinstance(node, ast.Dict):
                duplicate = any(setting(key) and number(value) for key, value in zip(node.keys, node.values))
            elif isinstance(node, ast.Assign):
                duplicate = number(node.value) and any(setting(target) for target in node.targets)
            elif isinstance(node, ast.AnnAssign):
                duplicate = setting(node.target) and number(node.value)
            elif isinstance(node, ast.keyword):
                duplicate = node.arg in REMINDER_DEFAULTS and number(node.value)
            elif isinstance(node, ast.Call) and len(node.args) >= 2:
                duplicate = setting(node.args[0]) and number(node.args[1])
            elif isinstance(node, ast.arguments):
                positional = node.posonlyargs + node.args
                pairs = list(zip(positional[-len(node.defaults):], node.defaults)) if node.defaults else []
                pairs += list(zip(node.kwonlyargs, node.kw_defaults))
                duplicate = any(arg.arg in REMINDER_DEFAULTS and number(value) for arg, value in pairs)
            if duplicate:
                offenders.append(f"{path.relative_to(root)}:{getattr(node, 'lineno', 1)}")
    assert not offenders, "Use reminder_settings instead of literal defaults: " + ", ".join(offenders)
