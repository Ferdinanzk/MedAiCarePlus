"""Pure-Python timing contract and a source guard for every live mood instruction path."""

import ast
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.services import live_mood_timing


@pytest.mark.parametrize("source", ["words", "face", "lift", "voice", "voice+face", None])
@pytest.mark.parametrize("armed, sounding", [(False, False), (True, False), (False, True), (True, True)])
@pytest.mark.parametrize("playing", [False, True])
def test_mood_timing_waits_for_words_or_an_answer(source, armed, sounding, playing):
    relay = SimpleNamespace(_armed=armed, _segment=object() if sounding else None, _robot_playing=playing)
    assert live_mood_timing.must_wait(relay, source) is (source == "words" or armed or sounding or playing)
    assert live_mood_timing.must_wait(relay, source, at_onset=True) is (source == "words")
    assert live_mood_timing.must_wait(relay, source, before_input=True) is (
        source == "words" or (source != "face" and (armed or sounding or playing)))
    assert live_mood_timing.must_wait(relay, source, suppressed=True)


def test_mood_timing_has_one_owner():
    root = Path(__file__).resolve().parents[1]
    owner = "app/services/live_mood_timing.py"
    session = "app/services/live_session.py"
    senders, deciders, formatters, appenders = [], [], [], []
    for path in (root / "app").rglob("*.py"):
        relative = path.relative_to(root).as_posix()
        tree = ast.parse(path.read_text(encoding="utf-8-sig"))
        parents = {child: parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}
        for node in ast.walk(tree):
            parent = node
            while parent in parents and not isinstance(parent, (ast.FunctionDef, ast.AsyncFunctionDef)):
                parent = parents[parent]
            function = getattr(parent, "name", "<module>")
            location = (relative, function)
            name = getattr(node, "attr", getattr(node, "id", None))
            if name == "_send_mood":
                senders.append(location)
            if name == "mood_note":
                formatters.append(location)
            if name == "instructions_append":
                appenders.append(location)
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and isinstance(node.func.value, ast.Name) and node.func.value.id == "live_mood_timing"
                    and node.func.attr == "must_wait"):
                deciders.append(location)
            # Mood helpers may not locally decide from reply state, even if they call the owner too.
            if isinstance(node, ast.Attribute) and node.attr in {"_segment", "_armed", "_robot_playing"}:
                if "mood" in function or "mood" in path.stem:
                    assert location == (owner, "must_wait"), f"second mood timing owner: {location}"
            if isinstance(node, ast.Return) and node.value is not None:
                attrs = {n.attr for n in ast.walk(node.value) if isinstance(n, ast.Attribute)}
                if {"_segment", "_armed"} <= attrs:
                    assert location == (owner, "must_wait"), f"copied reply timing decision: {location}"
    expected = [(session, "_tell_mood"), (session, "_release_mood")]
    assert sorted(senders) == sorted(expected)
    assert sorted(deciders) == sorted(expected)
    # The text-chat formatter is allowed; it does not append to a GPT-Live session.
    assert sorted(formatters) == sorted([(session, "_send_mood"),
                                         ("app/routers/api_device.py", "_answer_turn")])
    assert sorted(appenders) == sorted([(session, "_send_mood"), (session, "_tell_memory"), (session, "speak")])
    # Both guarded entry points must consult the owner and return before sending when it says to wait.
    tree = ast.parse((root / session).read_text(encoding="utf-8"))
    for function in (n for n in ast.walk(tree) if isinstance(n, ast.AsyncFunctionDef)
                     and n.name in {"_tell_mood", "_release_mood"}):
        gates = [n for n in function.body if isinstance(n, ast.If) and isinstance(n.test, ast.Call)
                 and isinstance(n.test.func, ast.Attribute) and n.test.func.attr == "must_wait"]
        assert len(gates) == 1 and isinstance(gates[0].body[-1], ast.Return)
        send = next(n for n in ast.walk(function) if isinstance(n, ast.Call)
                    and isinstance(n.func, ast.Attribute) and n.func.attr == "_send_mood")
        assert gates[0].end_lineno < send.lineno
