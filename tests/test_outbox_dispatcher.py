import asyncio
import datetime
import json
import sys
import types
import uuid

import pytest

_asyncpg_stub = types.ModuleType("asyncpg")
_asyncpg_stub.Pool = object
sys.modules.setdefault("asyncpg", _asyncpg_stub)

from app.services import line_pause, line_service, outbox, outbox_dispatcher

UTC = datetime.timezone.utc
NOW = datetime.datetime(2026, 9, 30, 8, 0, tzinfo=UTC)


class _Transaction:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False


class OutboxDB:
    """In-memory notification_outbox that understands the dispatcher's statements."""

    def __init__(self):
        self.rows = {}
        self.next_id = 1

    def add(self, *, priority=1, status="queued", attempts=0, next_attempt_at=NOW, line_id="U-family",
            messages=None, kind="other", reply_until=None):
        outbox_id = self.next_id
        self.next_id += 1
        payload = {"messages": messages or [{"type": "text", "text": f"m{outbox_id}"}]}
        if reply_until is not None:
            payload.update(reply_token="tok-secret", reply_until=reply_until.isoformat())
        self.rows[outbox_id] = {
            "outbox_id": outbox_id, "recipient_line_id": line_id, "priority": priority,
            "payload": json.dumps(payload),
            "status": status, "attempts": attempts, "next_attempt_at": next_attempt_at,
            "line_request_id": None, "last_error": None, "accepted_at": None, "kind": kind,
        }
        return outbox_id

    def transaction(self):
        return _Transaction()

    def _drop_token(self, query, outbox_id):
        """The statement `payload = payload - 'reply_token'` (JSONB minus a key)."""
        if "payload = payload - 'reply_token'" in query:
            payload = json.loads(self.rows[outbox_id]["payload"])
            payload.pop("reply_token", None)
            self.rows[outbox_id]["payload"] = json.dumps(payload)

    async def fetch(self, query, *args):
        assert "FOR UPDATE SKIP LOCKED" in query
        now, limit = args
        due = [dict(r) for r in self.rows.values()
               if r["status"] in ("queued", "failed") and r["next_attempt_at"] <= now]
        due.sort(key=lambda r: (r["priority"], r["next_attempt_at"]))
        return due[:limit]

    async def execute(self, query, *args):
        if "status='sending'" in query and query.lstrip().startswith("UPDATE") and "SET status='sending'" in query:
            for outbox_id in args[0]:
                self.rows[outbox_id]["status"] = "sending"
            return "UPDATE"
        if "SET status='accepted'" in query:
            outbox_id, request_id, accepted_at = args
            self._drop_token(query, outbox_id)
            row = self.rows[outbox_id]
            row.update(status="accepted", line_request_id=request_id, accepted_at=accepted_at,
                       attempts=row["attempts"] + 1, last_error=None)
            return "UPDATE"
        if "SET status='cancelled'" in query:
            outbox_id, error = args
            self._drop_token(query, outbox_id)
            row = self.rows[outbox_id]
            row.update(status="cancelled", attempts=row["attempts"] + 1, last_error=error)
            return "UPDATE"
        if "SET status='failed'" in query:
            outbox_id, attempts, next_attempt_at, error = args
            self._drop_token(query, outbox_id)
            self.rows[outbox_id].update(status="failed", attempts=attempts, next_attempt_at=next_attempt_at,
                                        last_error=error)
            return "UPDATE"
        if "SET status='queued'" in query:
            ids = args[0] if args else None
            count = 0
            for row in self.rows.values():
                if row["status"] == "sending" and (ids is None or row["outbox_id"] in ids):
                    row["status"] = "queued"
                    count += 1
            return f"UPDATE {count}"
        raise AssertionError(f"unexpected query: {query}")


class _Acquire:
    def __init__(self, conn):
        self.conn = conn

    async def __aenter__(self):
        return self.conn

    async def __aexit__(self, *args):
        return False


class _Pool:
    def __init__(self, conn):
        self.conn = conn

    def acquire(self):
        return _Acquire(self.conn)


class FakeLine:
    def __init__(self, results=None, reply_results=None):
        self.calls = []
        self.results = list(results or [])
        self.replies = []
        self.reply_results = list(reply_results or [])

    def reply_messages(self, reply_token, messages):
        self.replies.append((reply_token, messages))
        if self.reply_results:
            return self.reply_results.pop(0)
        return {"status": "accepted", "http_status": 200, "request_id": "reply-req", "error": None}

    def push_messages(self, to, messages, retry_key, *, kind):
        if line_pause.blocks(kind):
            return {"status": "paused", "http_status": None, "request_id": None, "error": "reminders_paused"}
        self.calls.append((to, messages, retry_key))
        self.kinds = getattr(self, "kinds", []) + [kind]
        if self.results:
            result = self.results.pop(0)
            if isinstance(result, BaseException):
                raise result
            return result
        return {"status": "accepted", "http_status": 200, "request_id": f"req-{len(self.calls)}", "error": None}


@pytest.fixture
def db(monkeypatch):
    database = OutboxDB()
    monkeypatch.setattr(outbox_dispatcher, "get_pool", lambda: _Pool(database))
    return database


def _use_line(monkeypatch, fake):
    monkeypatch.setattr(outbox_dispatcher.LineService, "get_instance", classmethod(lambda cls: fake))


def _key(outbox_id):
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"outbox:{outbox_id}"))


def test_retry_key_is_uuid5_of_outbox_id():
    assert outbox_dispatcher.retry_key(42) == _key(42)


def test_backoff_schedule_by_priority():
    assert [outbox_dispatcher.backoff_seconds(n, 0) for n in range(1, 7)] == [5, 15, 30, 60, 60, 60]
    assert [outbox_dispatcher.backoff_seconds(n, 1) for n in range(1, 7)] == [5, 15, 30, 600, 600, 600]


def test_dispatch_sends_due_rows_by_priority_and_marks_accepted(db, monkeypatch):
    normal = db.add(priority=1, next_attempt_at=NOW - datetime.timedelta(minutes=5))
    urgent = db.add(priority=0, next_attempt_at=NOW)
    future = db.add(priority=0, next_attempt_at=NOW + datetime.timedelta(seconds=1))
    done = db.add(status="accepted")
    fake = FakeLine()
    _use_line(monkeypatch, fake)

    assert asyncio.run(outbox_dispatcher.dispatch_once(now=NOW)) == 2

    assert [call[2] for call in fake.calls] == [_key(urgent), _key(normal)]
    assert fake.calls[0][0] == "U-family"
    assert fake.calls[0][1] == [{"type": "text", "text": f"m{urgent}"}]
    for outbox_id in (urgent, normal):
        assert db.rows[outbox_id]["status"] == "accepted"
        assert db.rows[outbox_id]["accepted_at"] is not None
        assert db.rows[outbox_id]["line_request_id"].startswith("req-")
    assert db.rows[future]["status"] == "queued"
    assert db.rows[done]["status"] == "accepted"


def test_duplicate_counts_as_accepted(db, monkeypatch):
    row = db.add()
    _use_line(monkeypatch, FakeLine([{"status": "duplicate", "http_status": 409, "request_id": "orig",
                                      "error": None}]))
    asyncio.run(outbox_dispatcher.dispatch_once(now=NOW))
    assert db.rows[row]["status"] == "accepted"
    assert db.rows[row]["line_request_id"] == "orig"


@pytest.mark.parametrize("priority, attempts, delay", [(1, 0, 5), (1, 1, 15), (1, 2, 30), (1, 3, 600), (0, 3, 60),
                                                        (0, 9, 60)])
def test_failure_backs_off(db, monkeypatch, priority, attempts, delay):
    row = db.add(priority=priority, attempts=attempts)
    _use_line(monkeypatch, FakeLine([{"status": "failed", "http_status": 500, "request_id": None,
                                      "error": "LINE API 500: boom"}]))
    asyncio.run(outbox_dispatcher.dispatch_once(now=NOW))
    stored = db.rows[row]
    assert stored["status"] == "failed"
    assert stored["attempts"] == attempts + 1
    assert stored["next_attempt_at"] == NOW + datetime.timedelta(seconds=delay)
    assert stored["last_error"] == "LINE API 500: boom"


def test_disabled_line_leaves_row_failed_with_backoff(db, monkeypatch):
    row = db.add()
    monkeypatch.setattr(line_service.LineService, "_available", False)
    monkeypatch.setattr(line_service.LineService, "_instance", line_service.LineService.__new__(
        line_service.LineService))
    asyncio.run(outbox_dispatcher.dispatch_once(now=NOW))
    stored = db.rows[row]
    assert stored["status"] == "failed"
    assert stored["attempts"] == 1
    assert stored["next_attempt_at"] == NOW + datetime.timedelta(seconds=5)
    assert stored["last_error"] == "LINE not configured"


def test_send_exception_is_recorded_as_failure(db, monkeypatch):
    row = db.add()
    _use_line(monkeypatch, FakeLine([RuntimeError("socket closed")]))
    asyncio.run(outbox_dispatcher.dispatch_once(now=NOW))
    assert db.rows[row]["status"] == "failed"
    assert "socket closed" in db.rows[row]["last_error"]


def test_interrupted_send_resends_once_with_same_retry_key(db, monkeypatch):
    """An interrupted attempt returns immediately with the same retry key for LINE de-duplication."""
    row = db.add(priority=0)

    class Crash(BaseException):
        pass

    first = FakeLine([Crash()])
    _use_line(monkeypatch, first)
    with pytest.raises(Crash):
        asyncio.run(outbox_dispatcher.dispatch_once(now=NOW))
    assert db.rows[row]["status"] == "queued"
    assert [call[2] for call in first.calls] == [_key(row)]

    second = FakeLine([{"status": "duplicate", "http_status": 409, "request_id": "orig", "error": None}])
    _use_line(monkeypatch, second)
    assert asyncio.run(outbox_dispatcher.dispatch_once(now=NOW)) == 1
    assert asyncio.run(outbox_dispatcher.dispatch_once(now=NOW)) == 0
    assert [call[2] for call in second.calls] == [_key(row)]
    assert db.rows[row]["status"] == "accepted"


def test_recover_stuck_after_process_crash(db, monkeypatch):
    row = db.add(status="sending")  # A real process crash cannot run the finally block.
    _use_line(monkeypatch, FakeLine())
    assert asyncio.run(outbox_dispatcher.dispatch_once(now=NOW)) == 0
    assert asyncio.run(outbox_dispatcher.recover_stuck()) == 1
    assert db.rows[row]["status"] == "queued"
    assert asyncio.run(outbox_dispatcher.dispatch_once(now=NOW)) == 1
    assert db.rows[row]["status"] == "accepted"


@pytest.mark.parametrize("cleanup_fails", [False, True])
def test_outcome_write_error_releases_batch_and_propagates(db, monkeypatch, capsys, cleanup_fails):
    first, second, third = [db.add() for _ in range(3)]
    unrelated = db.add(status="sending")
    execute = db.execute
    cleanup_queries = []
    error = RuntimeError("outcome write failed")

    async def failing_execute(query, *args):
        if "SET status='accepted'" in query and args[0] == second:
            raise error
        if "SET status='queued'" in query:
            cleanup_queries.append((query, args))
            if cleanup_fails:
                raise RuntimeError("database gone")
        return await execute(query, *args)

    monkeypatch.setattr(db, "execute", failing_execute)
    fake = FakeLine()
    _use_line(monkeypatch, fake)
    with pytest.raises(RuntimeError) as raised:
        asyncio.run(outbox_dispatcher.dispatch_once(now=NOW))
    assert raised.value is error
    assert db.rows[first]["status"] == "accepted"
    assert db.rows[first]["attempts"] == 1
    assert db.rows[first]["line_request_id"] == "req-1"
    assert db.rows[second]["status"] == ("sending" if cleanup_fails else "queued")
    assert db.rows[third]["status"] == ("sending" if cleanup_fails else "queued")
    assert db.rows[unrelated]["status"] == "sending"
    assert [call[2] for call in fake.calls] == [_key(first), _key(second)]
    assert len(cleanup_queries) == 1
    query, args = cleanup_queries[0]
    assert "WHERE outbox_id = ANY($1::bigint[]) AND status='sending'" in query
    assert args == ([first, second, third],)
    if cleanup_fails:
        assert "[Outbox] Batch re-queue failed: database gone" in capsys.readouterr().out
        monkeypatch.setattr(db, "execute", execute)
        assert asyncio.run(outbox_dispatcher.recover_stuck()) == 3


def test_run_logs_outcome_error_and_dispatches_again(db, monkeypatch, capsys):
    first, second, third = [db.add() for _ in range(3)]
    execute = db.execute
    failed = False
    wakes = []

    async def failing_once(query, *args):
        nonlocal failed
        if "SET status='accepted'" in query and args[0] == second and not failed:
            failed = True
            raise RuntimeError("outcome write failed")
        return await execute(query, *args)

    async def wait_for_wake(*, timeout):
        wakes.append(timeout)
        if len(wakes) == 1:
            assert [db.rows[i]["status"] for i in (first, second, third)] == ["accepted", "queued", "queued"]
        else:
            outbox_dispatcher._stopping = True

    monkeypatch.setattr(db, "execute", failing_once)
    monkeypatch.setattr(outbox, "wait_for_wake", wait_for_wake)
    monkeypatch.setattr(outbox_dispatcher, "_stopping", False)
    fake = FakeLine()
    _use_line(monkeypatch, fake)
    asyncio.run(outbox_dispatcher._run())
    assert "[Outbox] Dispatch failed: outcome write failed" in capsys.readouterr().out
    assert len(wakes) == 2
    assert [call[2] for call in fake.calls] == [_key(first), _key(second), _key(second), _key(third)]
    assert all(db.rows[i]["status"] == "accepted" for i in (first, second, third))


def test_cancellation_releases_unfinished_claimed_rows(db, monkeypatch):
    first, second, third = [db.add() for _ in range(3)]
    unrelated = db.add(status="sending")
    sent = []

    async def scenario():
        sending_second = asyncio.Event()

        async def send(row, now):
            sent.append(row["outbox_id"])
            if row["outbox_id"] == second:
                sending_second.set()
                await asyncio.Future()
            return {"status": "accepted", "request_id": "req-1"}

        monkeypatch.setattr(outbox_dispatcher, "_send", send)
        task = asyncio.create_task(outbox_dispatcher.dispatch_once(now=NOW))
        try:
            await asyncio.wait_for(sending_second.wait(), timeout=1)
        finally:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        assert task.cancelled()

    asyncio.run(scenario())
    assert sent == [first, second]
    assert db.rows[first]["status"] == "accepted"
    assert db.rows[second]["status"] == "queued"
    assert db.rows[third]["status"] == "queued"
    assert db.rows[unrelated]["status"] == "sending"


def test_claimed_row_cleanup_has_one_owner():
    import ast
    import inspect

    tree = ast.parse(inspect.getsource(outbox_dispatcher.dispatch_once))
    cleanups = [node for node in ast.walk(tree)
                if isinstance(node, ast.Constant) and isinstance(node.value, str)
                and "SET status='queued'" in node.value]
    assert len(cleanups) == 1
    assert any(cleanups[0] in list(ast.walk(statement))
               for node in ast.walk(tree) if isinstance(node, ast.Try)
               for statement in node.finalbody)


def test_stop_request_releases_unsent_claimed_rows(db, monkeypatch):
    first = db.add()
    second = db.add()

    class StoppingLine(FakeLine):
        def push_messages(self, to, messages, retry_key, *, kind):
            outbox_dispatcher._stopping = True
            return super().push_messages(to, messages, retry_key, kind=kind)

    fake = StoppingLine()
    _use_line(monkeypatch, fake)
    monkeypatch.setattr(outbox_dispatcher, "_stopping", False)
    asyncio.run(outbox_dispatcher.dispatch_once(now=NOW))
    assert len(fake.calls) == 1
    assert db.rows[first]["status"] == "accepted"
    assert db.rows[second]["status"] == "queued"


def test_start_recovers_then_dispatches_and_stop_is_clean(db, monkeypatch):
    stuck = db.add(status="sending", next_attempt_at=datetime.datetime.now(UTC) - datetime.timedelta(seconds=1))
    fake = FakeLine()
    _use_line(monkeypatch, fake)

    async def scenario():
        outbox._wake = None
        await outbox_dispatcher.start_dispatcher()
        for _ in range(100):
            if db.rows[stuck]["status"] == "accepted":
                break
            await asyncio.sleep(0.01)
        fresh = db.add(priority=0, next_attempt_at=datetime.datetime.now(UTC) - datetime.timedelta(seconds=1))
        outbox.wake()
        for _ in range(100):
            if db.rows[fresh]["status"] == "accepted":
                break
            await asyncio.sleep(0.01)
        started = asyncio.get_running_loop().time()
        await outbox_dispatcher.stop_dispatcher()
        return fresh, asyncio.get_running_loop().time() - started

    fresh, stop_elapsed = asyncio.run(scenario())
    assert db.rows[stuck]["status"] == "accepted"
    assert db.rows[fresh]["status"] == "accepted"
    assert [call[2] for call in fake.calls] == [_key(stuck), _key(fresh)]
    assert stop_elapsed < 1.0
    assert outbox_dispatcher._task is None


def test_push_messages_sends_retry_key_and_maps_statuses(monkeypatch):
    sent = []

    class Response:
        def __init__(self, status, headers=None, text=""):
            self.status_code = status
            self.headers = headers or {}
            self.text = text

    responses = [Response(200, {"x-line-request-id": "r1"}),
                 Response(409, {"x-line-request-id": "r2", "x-line-accepted-request-id": "r1"}),
                 Response(429, {"x-line-request-id": "r3"}, "rate limited")]

    def post(url, json=None, headers=None, timeout=None):
        sent.append((url, json, headers))
        return responses.pop(0)

    monkeypatch.setattr(line_service.requests, "post", post)
    monkeypatch.setattr(line_service.LineService, "_available", True)
    monkeypatch.setattr(line_service, "LINE_CHANNEL_ACCESS_TOKEN", "token")
    service = line_service.LineService.__new__(line_service.LineService)
    messages = [{"type": "text", "text": "hi"}]

    first = service.push_messages("U1", messages, "key-1", kind="other")
    assert first == {"status": "accepted", "http_status": 200, "request_id": "r1", "error": None}
    assert sent[0][0] == line_service.LINE_API_URL
    assert sent[0][1] == {"to": "U1", "messages": messages}
    assert sent[0][2]["X-Line-Retry-Key"] == "key-1"
    assert sent[0][2]["Authorization"] == "Bearer token"

    duplicate = service.push_messages("U1", messages, "key-1", kind="other")
    assert duplicate["status"] == "duplicate"
    assert duplicate["request_id"] == "r1"

    failed = service.push_messages("U1", messages, "key-2", kind="other")
    assert failed["status"] == "failed"
    assert failed["http_status"] == 429
    assert "rate limited" in failed["error"]


def test_push_messages_disabled_without_token(monkeypatch):
    monkeypatch.setattr(line_service.LineService, "_available", False)
    service = line_service.LineService.__new__(line_service.LineService)
    result = service.push_messages("U1", [], "key", kind="other")
    assert result["status"] == "disabled"


@pytest.fixture
def paused(monkeypatch):
    monkeypatch.setattr(outbox_dispatcher, "_stopping", False)  # an earlier test's stop leaves it set
    monkeypatch.setitem(line_pause._state, "paused", True)


def test_paused_kind_is_cancelled_not_retried(db, monkeypatch, paused):
    row = db.add(kind=line_pause.MED_REMINDER)
    fake = FakeLine()
    _use_line(monkeypatch, fake)
    asyncio.run(outbox_dispatcher.dispatch_once(now=NOW))
    assert db.rows[row]["status"] == "cancelled"
    assert db.rows[row]["last_error"] == "reminders_paused"
    assert db.rows[row]["attempts"] == 1
    assert fake.calls == []


def test_paused_row_stays_cancelled_after_resume(db, monkeypatch, paused):
    row = db.add(kind=line_pause.MED_REMINDER)
    fake = FakeLine()
    _use_line(monkeypatch, fake)
    asyncio.run(outbox_dispatcher.dispatch_once(now=NOW))
    monkeypatch.setitem(line_pause._state, "paused", False)
    assert asyncio.run(outbox_dispatcher.dispatch_once(now=NOW + datetime.timedelta(hours=1))) == 0
    assert db.rows[row]["status"] == "cancelled"
    assert fake.calls == []


def test_other_kinds_send_while_paused(db, monkeypatch, paused):
    row = db.add(kind="dose_confirm")
    fake = FakeLine()
    _use_line(monkeypatch, fake)
    asyncio.run(outbox_dispatcher.dispatch_once(now=NOW))
    assert db.rows[row]["status"] == "accepted"
    assert fake.kinds == ["dose_confirm"]


def test_fresh_reply_token_uses_reply(db, monkeypatch):
    row = db.add(kind="dose_confirm_reply", reply_until=NOW + datetime.timedelta(seconds=30))
    fake = FakeLine()
    _use_line(monkeypatch, fake)
    monkeypatch.setattr(outbox_dispatcher, "_stopping", False)   # an earlier test's stop leaves it set
    assert asyncio.run(outbox_dispatcher.dispatch_once(now=NOW)) == 1
    assert db.rows[row]["status"] == "accepted"
    assert len(fake.replies) == 1 and fake.replies[0][0] == "tok-secret" and fake.calls == []


def test_invalid_reply_token_falls_back_to_push(db, monkeypatch):
    row = db.add(kind="dose_confirm_reply", reply_until=NOW + datetime.timedelta(seconds=30))
    fake = FakeLine(reply_results=[{"status": "invalid_token", "http_status": 400, "request_id": None,
                                    "error": None}])
    _use_line(monkeypatch, fake)
    monkeypatch.setattr(outbox_dispatcher, "_stopping", False)   # an earlier test's stop leaves it set
    asyncio.run(outbox_dispatcher.dispatch_once(now=NOW))
    assert len(fake.replies) == 1 and len(fake.calls) == 1
    assert db.rows[row]["status"] == "accepted" and db.rows[row]["last_error"] is None


def test_old_reply_token_goes_by_push(db, monkeypatch):
    row = db.add(kind="dose_confirm_reply", reply_until=NOW - datetime.timedelta(seconds=1))
    fake = FakeLine()
    _use_line(monkeypatch, fake)
    monkeypatch.setattr(outbox_dispatcher, "_stopping", False)   # an earlier test's stop leaves it set
    asyncio.run(outbox_dispatcher.dispatch_once(now=NOW))
    assert fake.replies == [] and len(fake.calls) == 1
    assert db.rows[row]["status"] == "accepted"


def test_the_spent_reply_token_leaves_the_row_whatever_the_outcome(db, monkeypatch):
    """Final review F5: the token is spent after the attempt, and rows go into account exports and backups."""
    accepted = db.add(kind="dose_confirm_reply", reply_until=NOW + datetime.timedelta(seconds=30))
    failed = db.add(kind="dose_confirm_reply", reply_until=NOW + datetime.timedelta(seconds=30))
    fake = FakeLine(reply_results=[{"status": "accepted", "http_status": 200, "request_id": None, "error": None},
                                   {"status": "invalid_token", "http_status": 400, "request_id": None,
                                    "error": None}],
                    results=[{"status": "failed", "http_status": 500, "request_id": None, "error": "boom"}])
    _use_line(monkeypatch, fake)
    monkeypatch.setattr(outbox_dispatcher, "_stopping", False)   # an earlier test's stop leaves it set
    asyncio.run(outbox_dispatcher.dispatch_once(now=NOW))
    assert db.rows[accepted]["status"] == "accepted" and db.rows[failed]["status"] == "failed"
    for row_id in (accepted, failed):
        payload = json.loads(db.rows[row_id]["payload"])
        assert "reply_token" not in payload and "tok-secret" not in db.rows[row_id]["payload"]
        assert "reply_until" in payload and payload["messages"]


def test_a_paused_row_loses_its_reply_token_too(db, monkeypatch, paused):
    row = db.add(kind=line_pause.MED_REMINDER, reply_until=NOW - datetime.timedelta(seconds=1))   # token still stored
    _use_line(monkeypatch, FakeLine())
    asyncio.run(outbox_dispatcher.dispatch_once(now=NOW))
    assert db.rows[row]["status"] == "cancelled" and "reply_token" not in json.loads(db.rows[row]["payload"])
