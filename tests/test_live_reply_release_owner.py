"""Immediate and held GPT replies record their release in one place."""

import ast
from pathlib import Path

import pytest


OWNER = ("services/live_session.py", "_release_reply")
TIMINGS = {"first_audio_ms", "hold_ms"}


def _release_writers(sources):
    writers = set()
    for path, source in sources:
        tree = ast.parse(source)
        parents = {child: parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}
        for node in ast.walk(tree):
            release = (isinstance(node, ast.Attribute) and node.attr == "released_at"
                       and isinstance(node.ctx, ast.Store))
            timing = (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                      and node.func.attr == "setdefault" and node.args
                      and isinstance(node.args[0], ast.Constant) and node.args[0].value in TIMINGS)
            timing = timing or (isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Store)
                                and isinstance(node.slice, ast.Constant) and node.slice.value in TIMINGS)
            if not (release or timing):
                continue
            parent = node
            while parent in parents and not isinstance(parent, (ast.FunctionDef, ast.AsyncFunctionDef)):
                parent = parents[parent]
            writers.add((path, getattr(parent, "name", "<module>")))
    return writers


def _app_sources():
    app = Path(__file__).resolve().parents[1] / "app"
    return [(path.relative_to(app).as_posix(), path.read_text(encoding="utf-8-sig"))
            for path in app.rglob("*.py")]


def _assert_release_owner(sources):
    assert _release_writers(sources) == {OWNER}, "reply release timing has another owner"


def test_reply_release_has_one_owner():
    sources = _app_sources()
    _assert_release_owner(sources)
    session = ast.parse(dict(sources)[OWNER[0]])
    callers = {node.name for node in ast.walk(session)
               if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
               and any(isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
                       and call.func.attr == OWNER[1] for call in ast.walk(node))}
    assert callers == {"_drain"}


@pytest.mark.parametrize("duplicate", [
    "segment.released_at = now",
    "relay._reply_metrics.setdefault('first_audio_ms', 0)",
    "relay._reply_metrics['hold_ms'] = 0",
])
def test_release_owner_guard_rejects_a_duplicate(duplicate):
    sources = _app_sources()
    sources.append(("services/duplicate.py", f"def other(relay, segment, now):\n    {duplicate}\n"))
    with pytest.raises(AssertionError, match="another owner"):
        _assert_release_owner(sources)
