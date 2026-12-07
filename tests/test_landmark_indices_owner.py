"""The compact landmark wire format has one owner."""

import ast
from pathlib import Path

from app.services.landmarks.packets import FACE_INDICES, HAND_INDICES


def test_landmark_indices_have_one_owner():
    app = Path(__file__).resolve().parents[1] / "app"
    copies = []
    for path in sorted(app.rglob("*.py")):
        if path == app / "services" / "landmarks" / "packets.py":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8-sig"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, (ast.Tuple, ast.List)):
                try:
                    value = tuple(ast.literal_eval(node))
                except (ValueError, TypeError):
                    continue
                if value in (FACE_INDICES, HAND_INDICES):
                    copies.append(f"{path.relative_to(app)}:{node.lineno}")
    assert not copies, f"Import landmark indices from landmarks.packets: {copies}"


def test_monitor_exports_the_wire_format_indices():
    from app.services import monitor_service

    assert monitor_service.FACE_INDICES is FACE_INDICES
    assert monitor_service.HAND_INDICES is HAND_INDICES
