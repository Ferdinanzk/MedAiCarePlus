"""Keep emotion alert policy in one function, including the face job's patient copy."""

import ast
from pathlib import Path


def emotion_enqueue_owners(source):
    tree = ast.parse(source)
    parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
    owners = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
        if not name.startswith("enqueue"):
            continue
        if not any(isinstance(value, ast.Constant) and value.value == "emotion_alert"
                   for value in ast.walk(node)):
            continue
        scope = parents.get(node)
        while scope is not None and not isinstance(scope, (ast.FunctionDef, ast.AsyncFunctionDef)):
            scope = parents.get(scope)
        owners.append(scope.name if scope else "<module>")
    return owners


def test_emotion_alert_enqueue_has_one_owner():
    root = Path(__file__).resolve().parents[1]
    owners = [(path.relative_to(root).as_posix(), owner)
              for path in (root / "app").rglob("*.py")
              for owner in emotion_enqueue_owners(path.read_text(encoding="utf-8-sig"))]
    assert owners
    assert set(owners) == {("app/services/emotion_alert.py", "send")}


def test_emotion_alert_guard_detects_a_second_sender():
    assert emotion_enqueue_owners(
        'async def duplicate(conn):\n'
        '    await outbox.enqueue_to_contacts(conn, 1, kind="emotion_alert")\n') == ["duplicate"]
