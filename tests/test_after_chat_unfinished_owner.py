"""Unfinished post-chat SQL ownership and exact query compatibility."""

import ast
from pathlib import Path
import re


APP = Path(__file__).resolve().parents[1] / "app"


def test_after_chat_unfinished_has_one_owner():
    copies = []
    pattern = re.compile(
        r"after_chat_state\s*=\s*'pending'\s+OR\s*\(\s*after_chat_state\s*=\s*'failed'"
        r"\s+AND\s+after_chat_attempts\s*<", re.I)
    for path in sorted(APP.rglob("*.py")):
        if path == APP / "services" / "after_chat.py":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8-sig"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and pattern.search(node.value):
                copies.append(f"{path.relative_to(APP)}:{node.lineno}")
    assert not copies, f"Use after_chat.UNFINISHED_SQL: {copies}"


def test_unfinished_queries_and_arguments_are_unchanged(monkeypatch):
    import asyncio
    from app.jobs import after_chat_job
    from app.services import after_chat

    class Conn:
        def __init__(self):
            self.calls = []

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        def transaction(self):
            return self

        def acquire(self):
            return self

        async def fetch(self, query, *args):
            self.calls.append((query, args))
            return []

    conn = Conn()
    monkeypatch.setattr(after_chat, "_running", {"b", "a"})
    monkeypatch.setattr(after_chat_job, "get_pool", lambda: conn)
    monkeypatch.setattr(after_chat_job, "_robots_present", lambda: [])
    asyncio.run(after_chat_job.run_after_chat_sweep())
    assert len(conn.calls) == 3
    stale, sweep = conn.calls[1:]
    assert stale == ((f"UPDATE conversation SET {after_chat._END_UNFINISHED}, after_chat_attempts = GREATEST(after_chat_attempts, $1) "
            "WHERE (after_chat_state = 'pending' OR (after_chat_state = 'failed' AND after_chat_attempts < $1)) "
            "AND ended_at <= NOW() - make_interval(days => $2) AND NOT (conversation_id::text = ANY($3::text[])) "
            "RETURNING conversation_id, u_id, after_chat_state"), (after_chat.MAX_ATTEMPTS, after_chat.RETRY_DAYS, ["a", "b"]))
    assert sweep == (("SELECT conversation_id, u_id FROM conversation "
            "WHERE (after_chat_state = 'pending' OR (after_chat_state = 'failed' AND after_chat_attempts < $1)) "
            "AND (end_reason = 'abandoned' OR ended_at < NOW() - INTERVAL '1 minute') "
            "AND ended_at > NOW() - make_interval(days => $3) "
            "ORDER BY ended_at LIMIT $2"), (after_chat.MAX_ATTEMPTS, after_chat_job.BATCH, after_chat.RETRY_DAYS))
