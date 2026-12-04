"""The robot's log upload (POST /api/device/logs, services/robot_log.py, 2 Dec 2026)."""

import asyncio
import sys
import types
import uuid

import pytest
from fastapi.testclient import TestClient

_asyncpg_stub = types.ModuleType("asyncpg")
_asyncpg_stub.Pool = object
sys.modules.setdefault("asyncpg", _asyncpg_stub)

from app.config import DEVICE_PORT, PUBLIC_PORT  # noqa: E402
from app.main import app  # noqa: E402
from app.routers import api_device  # noqa: E402
from app.services import robot_log  # noqa: E402
from app.services.device_auth import get_device  # noqa: E402

DEVICE_ID = str(uuid.uuid4())


class FakeConn:
    def __init__(self, new=None):
        self.executed = []
        self.new = new

    async def execute(self, query, *args):
        self.executed.append((query, args))
        if query.startswith("INSERT INTO robot_log"):
            return f"INSERT 0 {len(args[2]) if self.new is None else self.new}"
        return "DELETE 0"


class FakePool:
    def __init__(self, conn):
        self.conn = conn

    def acquire(self):
        conn = self.conn

        class _Ctx:
            async def __aenter__(self):
                return conn

            async def __aexit__(self, *args):
                return False
        return _Ctx()


def line(**over):
    base = {"t": 1796175655.25, "src": "reachy-mini-daemon", "lvl": 4, "msg": "Motor communication error!",
            "id": "a1b2c3d4e5f60718", "boot": "9f0e"}
    return {**base, **over}


@pytest.fixture
def robot(monkeypatch):
    conn = FakeConn()
    monkeypatch.setattr(app, "dependency_overrides",
                        {get_device: lambda: {"device_id": DEVICE_ID, "u_id": 7}})
    monkeypatch.setattr(api_device, "get_pool", lambda: FakePool(conn))
    monkeypatch.setattr(robot_log, "_last_sweep", 0.0)
    return types.SimpleNamespace(conn=conn, client=TestClient(app, base_url=f"http://testserver:{DEVICE_PORT}"),
                                 browser=TestClient(app, base_url=f"http://testserver:{PUBLIC_PORT}"))


def test_lines_are_stored_for_the_robots_own_patient(robot):
    answer = robot.client.post("/api/device/logs", json={"lines": [line(), line(id="00ff00ff00ff00ff", lvl=6,
                                                                                 msg="[MOTORS] mode enabled")]})
    assert answer.status_code == 200 and answer.json() == {"stored": 2}
    query, args = robot.conn.executed[0]
    assert query == robot_log.INSERT_SQL and "ON CONFLICT (device_id, line_id) DO NOTHING" in query
    assert args[:2] == (DEVICE_ID, 7)
    assert args[2] == [1796175655.25, 1796175655.25]
    assert args[4] == [4, 6] and args[6] == ["a1b2c3d4e5f60718", "00ff00ff00ff00ff"] and args[7] == ["9f0e", "9f0e"]


def test_a_repeated_batch_counts_only_new_lines(robot):
    robot.conn.new = 0
    answer = robot.client.post("/api/device/logs", json={"lines": [line()]})
    assert answer.json() == {"stored": 0}


def test_an_empty_batch_writes_nothing(robot):
    answer = robot.client.post("/api/device/logs", json={"lines": []})
    assert answer.json() == {"stored": 0}
    assert not any(q.startswith("INSERT") for q, _ in robot.conn.executed)


def test_the_route_is_on_the_device_port_only(robot):
    assert robot.browser.post("/api/device/logs", json={"lines": [line()]}).status_code == 404


@pytest.mark.parametrize("bad", [{"id": "not-hex!"}, {"lvl": 9}, {"t": 12}, {"id": "abc"}])
def test_malformed_lines_are_refused(robot, bad):
    assert robot.client.post("/api/device/logs", json={"lines": [line(**bad)]}).status_code == 422


def test_more_than_1000_lines_is_refused(robot):
    lines = [line(id=f"{n:016x}") for n in range(1001)]
    assert robot.client.post("/api/device/logs", json={"lines": lines}).status_code == 422


def test_nul_is_removed_and_long_text_cut():
    conn = FakeConn()
    asyncio.run(robot_log.store(conn, DEVICE_ID, 7, [line(msg="a\x00b" + "x" * 9000, src="s" * 150)]))
    args = conn.executed[0][1]
    assert args[5][0].startswith("abx") and len(args[5][0]) == robot_log.MAX_MESSAGE
    assert args[3] == ["s" * robot_log.MAX_SOURCE]


def test_old_lines_are_swept_at_most_once_an_hour(monkeypatch):
    monkeypatch.setattr(robot_log, "_last_sweep", 0.0)
    clock = [10_000.0]
    monkeypatch.setattr(robot_log.time, "monotonic", lambda: clock[0])
    conn = FakeConn()
    asyncio.run(robot_log.store(conn, DEVICE_ID, 7, [line()]))
    asyncio.run(robot_log.store(conn, DEVICE_ID, 7, [line()]))
    clock[0] += robot_log.SWEEP_EVERY_SECONDS
    asyncio.run(robot_log.store(conn, DEVICE_ID, 7, [line()]))
    sweeps = [q for q, _ in conn.executed if q == robot_log.SWEEP_SQL]
    assert len(sweeps) == 2 and "30 days" in robot_log.SWEEP_SQL
