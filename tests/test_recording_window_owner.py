"""Ready candidates and event clips share one recording window."""

import ast
from pathlib import Path


APP = Path(__file__).resolve().parents[1] / "app"


def test_recording_window_value_and_types_are_unchanged():
    from app.services import dose_video, monitor_service, recording_rules

    assert recording_rules.RECORDING_WINDOW_SECONDS == 15.0
    assert type(recording_rules.RECORDING_WINDOW_SECONDS) is float
    assert monitor_service.READY_CANDIDATE_SECONDS == recording_rules.RECORDING_WINDOW_SECONDS
    assert dose_video.EVENT_MAX_SECONDS == recording_rules.RECORDING_WINDOW_SECONDS
    assert type(monitor_service.READY_CANDIDATE_SECONDS) is float
    assert type(dose_video.EVENT_MAX_SECONDS) is float


def test_recording_window_has_one_owner():
    aliases = {
        ("services/monitor_service.py", "READY_CANDIDATE_SECONDS"),
        ("services/dose_video.py", "EVENT_MAX_SECONDS"),
    }
    names = {name for _, name in aliases} | {"RECORDING_WINDOW_SECONDS"}
    seen = []
    copies = []
    for path in sorted(APP.rglob("*.py")):
        if path == APP / "services" / "recording_rules.py":
            continue
        relative = path.relative_to(APP).as_posix()
        tree = ast.parse(path.read_text(encoding="utf-8-sig"), filename=relative)
        for node in ast.walk(tree):
            if not isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
                continue
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                for name in ast.walk(target):
                    if not isinstance(name, ast.Name) or name.id not in names:
                        continue
                    key = (relative, name.id)
                    if (key in aliases and key not in seen and node in tree.body
                            and isinstance(node, (ast.Assign, ast.AnnAssign))
                            and isinstance(node.value, ast.Name)
                            and node.value.id == "RECORDING_WINDOW_SECONDS"):
                        seen.append(key)
                    else:
                        copies.append(f"{relative}:{node.lineno}")
    assert not copies, f"Use recording_rules.RECORDING_WINDOW_SECONDS: {copies}"
    assert set(seen) == aliases
