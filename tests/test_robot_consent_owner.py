"""Keep the robot's core/camera consent rule in consent_service."""
import ast
from pathlib import Path


def test_robot_consent_has_one_owner():
    root = Path(__file__).resolve().parents[1]
    owner = root / "app/services/consent_service.py"
    # These are camera-only checks, not copies of the combined robot gate.
    # Pairing's dependency checks core earlier; memory checks its own scopes first.
    # Keep the existing state-fetch timing and separate rejection paths intact.
    camera_only = {
        ("app/routers/api_reachy.py", "pair"),
        ("app/services/medication_memory.py", "build_block"),
    }
    offenders = []
    for path in sorted((root / "app").rglob("*.py")):
        if path == owner:
            continue
        relative = path.relative_to(root).as_posix()
        tree = ast.parse(path.read_text(encoding="utf-8-sig"), filename=relative)
        allowed = set()
        for function in tree.body:
            if isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)) and (
                relative, function.name
            ) in camera_only:
                for statement in function.body:
                    # Exempt only the existing standalone camera expression.
                    expression = None
                    if relative == "app/routers/api_reachy.py" and isinstance(statement, ast.If):
                        if isinstance(statement.test, ast.UnaryOp) and isinstance(statement.test.op, ast.Not):
                            expression = statement.test.operand
                    elif isinstance(statement, ast.Assign) and any(
                        isinstance(target, ast.Name) and target.id == "camera" for target in statement.targets
                    ):
                        expression = statement.value
                    state_name = "state" if relative == "app/routers/api_reachy.py" else "consent"
                    expected = ast.parse(
                        f'consent_service.is_current({state_name}, "robot_camera")', mode="eval"
                    ).body
                    if expression is not None and ast.dump(expression) == ast.dump(expected):
                        allowed.add(expression)
        for node in ast.walk(tree):
            duplicate = False
            if isinstance(node, ast.Call):
                name = getattr(node.func, "attr", getattr(node.func, "id", None))
                arguments = node.args + [keyword.value for keyword in node.keywords]
                duplicate = name == "is_current" and node not in allowed and any(
                    isinstance(arg, ast.Constant) and arg.value == "robot_camera" for arg in arguments
                )
            elif isinstance(node, (ast.Tuple, ast.List, ast.Set, ast.BoolOp)):   # not a Dict: legal_service.KIND_SCOPES maps notice kinds
                scopes = {child.value for child in ast.walk(node)
                          if isinstance(child, ast.Constant) and isinstance(child.value, str)}
                duplicate = {"core", "robot_camera"} <= scopes
            if duplicate:
                offenders.append(f"{relative}:{node.lineno}")
    assert not offenders, "Use consent_service's robot consent owner: " + ", ".join(offenders)
