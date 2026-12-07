"""The four check-in consent scopes are owned by reachy_tasks."""

import ast
from pathlib import Path


APP = Path(__file__).resolve().parents[1] / "app"


def test_checkin_scopes_are_unchanged():
    from app.services import reachy_tasks

    assert reachy_tasks.CHECKIN_SCOPES == (
        "robot_microphone", "cloud_voice", "conversation_analysis", "safety_alerts",
    )


def test_checkin_scopes_have_one_owner():
    from app.services import reachy_tasks

    scopes = set(reachy_tasks.CHECKIN_SCOPES)
    copies = []
    for path in sorted(APP.rglob("*.py")):
        if path == APP / "services" / "reachy_tasks.py":
            continue
        relative = path.relative_to(APP).as_posix()
        tree = ast.parse(path.read_text(encoding="utf-8-sig"), filename=relative)
        for node in ast.walk(tree):
            if not isinstance(node, (ast.Tuple, ast.List, ast.Set)):
                continue
            if (len(node.elts) == len(scopes)
                    and all(isinstance(item, ast.Constant) and isinstance(item.value, str)
                            for item in node.elts)
                    and {item.value for item in node.elts} == scopes):
                copies.append(f"{relative}:{node.lineno}")
    assert not copies, f"Use reachy_tasks.CHECKIN_SCOPES: {copies}"
