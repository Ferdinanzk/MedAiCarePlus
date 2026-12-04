"""29 Nov 2026, 15:48:23 yes -> 15:49:05.9 WATCHING: a heartbeat used to interrupt the chat with
the medicine ending, lie down and wake again. The 30 Nov decision keeps only the one-flow handoff and restores
the deployed due-task and immediate-start behavior. These regressions use the real relay/registry and native
medicine queue path over fake services; no network, Docker or database server is needed. Robot app 0.18.25
consumes task_due_handoff and payload.handoff. Existing demo and praise-guard tests are deliberately untouched.
"""

import asyncio
import json
import logging
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from tests import test_live_tool_backstop as backstop
from tests import test_tool_registry as registry_tests
from tests import test_reachy_tasks as task_tests
from tests.test_live_relay_chat import _live, _reachy, _said, _sound, _step
from app import config
from app.routers import api_device
from app.services import consent_service, live_session, memory, reachy_tasks, tool_registry

world = backstop.world
native_visit = registry_tests.native_visit
now = registry_tests.now
db = task_tests.db


@pytest.fixture(autouse=True)
def local_only(monkeypatch):
    monkeypatch.setattr(config, "LIVE_TOOLS", True)
    monkeypatch.setattr(api_device, "_live_chats", {})
    monkeypatch.setattr(reachy_tasks, "find_live_chat", api_device._live_chats.get)


@pytest.fixture
def queue(native_visit, monkeypatch):
    """A queued reminder already owns dose 2. The native enqueue fixture always returns that same task;
    detail writes, the heartbeat's due-row read and the payload all see the same persisted mark.
    """
    backend, conn, calls = native_visit
    task = {"task_id": conn.task_id, "u_id": 7, "intk_ids": [2], "detail": {}, "status": "queued",
            "slot_time": registry_tests.at(20), "expires_at": registry_tests.at(21),
            "reason": "upcoming", "attempt": 1}
    old_val, old_fetch, old_row, old_execute = conn.fetchval, conn.fetch, conn.fetchrow, conn.execute
    conversations = {}

    async def execute(query, *args):
        if query.startswith("UPDATE reachy_task SET detail") and "'handoff'" in query:
            task["detail"]["handoff"] = json.loads(args[1])
        return await old_execute(query, *args)
    conn.task_ids = [2]

    async def fetchval(query, *args):
        if query == reachy_tasks.MEDICINE_END_SQL:
            row = conversations.get(args[1], {})
            return 1 if row.get("u_id") == args[0] and row.get("ended_at") and row.get("end_reason") == "medicine" else None
        if query.startswith("SELECT EXISTS (SELECT 1 FROM reachy_task t"):
            return task["status"] == "queued"
        if query == api_device.MIC_MUTED_SQL:
            return False
        return await old_val(query, *args)

    async def fetch(query, *args):
        if query.startswith("SELECT t.task_id, t.intk_ids, t.detail"):
            assert args == (7,) and "UNION ALL" in query and "retry_due" in query
            assert reachy_tasks._leasable_sql() in query
            return [dict(task)] if task["status"] == "queued" else []
        if query.startswith("SELECT i.intk_id, m.med_id, m.med_name, m.pill_description"):
            return [{"intk_id": 2, "med_id": 10, "med_name": "Allegra", "pill_description": None,
                     "dose_form": "solid_oral", "units_per_dose": 1, "intake_stats": "pending",
                     "schedule_time": {}, "instructions": None, "intake_time_stamp": registry_tests.at(20)}]
        return await old_fetch(query, *args)

    async def fetchrow(query, *args):
        if "FROM notification_settings" in query:
            return None  # heartbeat timing defaults; no saved settings in this handoff fixture
        if query.startswith("SELECT u.name, d.auto_record"):
            return {"name": "Aisha", "auto_record": True, "paired": True}
        return await old_row(query, *args)

    monkeypatch.setattr(conn, "execute", execute)
    monkeypatch.setattr(conn, "fetchval", fetchval)
    monkeypatch.setattr(conn, "fetch", fetch)
    monkeypatch.setattr(conn, "fetchrow", fetchrow)
    monkeypatch.setattr(api_device, "get_pool", lambda: registry_tests.Pool(conn))
    monkeypatch.setattr(reachy_tasks, "extend_leases", AsyncMock())
    monkeypatch.setattr(reachy_tasks, "extend_for_companion", AsyncMock())
    monkeypatch.setattr(reachy_tasks, "companion_task", AsyncMock(return_value=None))
    monkeypatch.setattr(consent_service, "get_state", AsyncMock(return_value=backstop.relay_chat.ALLOWED))
    monkeypatch.setattr(consent_service, "fetch_state", AsyncMock(return_value=backstop.relay_chat.ALLOWED))
    monkeypatch.setattr(memory, "call_name", AsyncMock(return_value="Aisha"))
    return SimpleNamespace(backend=backend, conn=conn, calls=calls, task=task, conversations=conversations)


async def heartbeat():
    return await api_device.heartbeat(api_device.HeartbeatPayload(companion=True),
                                      {"u_id": 7, "device_id": "device-1", "revoked": False,
                                       "consent_current": True})


async def chat(world, queue):
    queue.backend.medicine_names.add("Allegra")  # agent_bridge's asynchronous preload in a real chat
    relay, running, _ = await backstop._with_tools(world, queue.backend, clock=world.clock)
    relay.companion = True
    relay._stretch_started_at = world.clock()
    relay.tools.monotonic = world.clock
    relay._sync_tools()
    queue.conversations[relay.conversation_id] = world.db.conversations[relay.conversation_id]
    api_device._live_chats[7] = relay
    relay.on_over = lambda: api_device._live_chats.pop(7, None)
    await _live(world, _said("今天很開心"), _sound(), _reachy("和您聊天很開心。"))
    return relay, running



def test_models_own_start_marks_reused_task_and_hands_off(world, queue, now, caplog):
    async def scenario():
        relay, running = await chat(world, queue)
        world.clients[-1].requested.append("start_pill_intake_detection")
        result = await relay.tools.execute("start_pill_intake_detection", {"medication_name": "Allegra"})
        assert result["ok"] and result["result"]["task_id"] == queue.conn.task_id
        assert queue.calls == [("enqueue", [2]), ("begin", queue.conn.task_id)]
        assert queue.task["detail"]["handoff"] == {
            "from": "chat", "conversation_id": relay.conversation_id, "at": registry_tests.at(20, 15).isoformat()}
        body = await heartbeat()
        assert body["task_due"] is body["task_due_handoff"] is True
        assert (await reachy_tasks.task_payload(queue.conn, queue.task))["handoff"] == "chat"
        assert queue.conn.intakes[2]["intake_stats"] == "pending"
        await backstop._end(world, running)
    with caplog.at_level(logging.INFO):
        asyncio.run(scenario())
    assert caplog.text.count("the patient agreed; the medicine task") == 1


@pytest.mark.parametrize("words", ["我現在要吃 Allegra", "我現在要吃藥"])
def test_backstop_starts_immediately_and_marks_handoff(world, queue, now, words):
    async def scenario():
        relay, running = await chat(world, queue)
        await _step(world, relay, 2)
        await _live(world, _said(words))
        await _step(world, relay, live_session.INTENT_WAIT_SECONDS + 0.1)
        await asyncio.gather(*list(relay._intent_tasks))
        assert relay._backstop_runs[-1]["tool"] == "start_pill_intake_detection"
        assert queue.calls == [("enqueue", [2]), ("begin", queue.conn.task_id)]
        assert "吃藥模式" in world.clients[-1].commentaries[-1]
        body = await heartbeat()
        assert body["task_due"] is body["task_due_handoff"] is True
        assert (await reachy_tasks.task_payload(queue.conn, queue.task))["handoff"] == "chat"
        await backstop._end(world, running)
    asyncio.run(scenario())


@pytest.mark.parametrize("age,fresh", [(0, True), (119, True), (120, True), (120.001, False), (600, False), (-1, False)])
def test_mark_freshness_controls_flag_and_payload_without_hiding_due(world, queue, now, age, fresh):
    async def scenario():
        relay, running = await chat(world, queue)
        queue.task["detail"]["handoff"] = {
            "from": "chat", "conversation_id": relay.conversation_id,
            "at": (registry_tests.at(20, 15) - timedelta(seconds=age)).isoformat()}
        body = await heartbeat()
        assert body["task_due"] is True and body["task_due_handoff"] is fresh
        assert ("handoff" in await reachy_tasks.task_payload(queue.conn, queue.task)) is fresh
        await backstop._end(world, running)
    asyncio.run(scenario())


@pytest.mark.parametrize("ending,age,handoff", [
    ("medicine", 0, True), ("medicine", 121, False), ("goodbye", 0, False),
    ("patient_left", 0, False), ("error", 0, False), ("stopped", 0, False), ("fallback", 0, False),
    ("risk", 0, False), ("web_ended", 0, False),
])
def test_only_fresh_intentional_medicine_ending_keeps_payload_handoff(world, queue, now, ending, age, handoff):
    async def scenario():
        relay, running = await chat(world, queue)
        await relay.tools.execute("start_pill_intake_detection", {"medication_name": "Allegra"})
        queue.task["detail"]["handoff"]["at"] = (registry_tests.at(20, 15) - timedelta(seconds=age)).isoformat()
        relay._finish("fallback" if ending == "fallback" else "end", ending)
        await backstop.relay_chat._over(world, running)
        assert 7 not in api_device._live_chats
        body = await heartbeat()
        assert body["task_due"] is True and body["task_due_handoff"] is False
        assert ("handoff" in await reachy_tasks.task_payload(queue.conn, queue.task)) is handoff
    asyncio.run(scenario())


@pytest.mark.parametrize("mark", [None, {}, {"from": "chat"}, {"from": "chat", "conversation_id": "c", "at": "bad"},
                                  {"from": "chat", "conversation_id": "c", "at": "2026-10-12T20:15:00"}])
def test_malformed_marks_never_enable_handoff(queue, now, mark):
    queue.task["detail"]["handoff"] = mark
    assert reachy_tasks.chat_handoff(queue.task) is False


def test_other_conversations_mark_does_not_trigger_heartbeat_handoff(world, queue, now):
    async def scenario():
        relay, running = await chat(world, queue)
        queue.task["detail"]["handoff"] = {
            "from": "chat", "conversation_id": "other-chat", "at": registry_tests.at(20, 15).isoformat()}
        body = await heartbeat()
        assert body["task_due"] is True and body["task_due_handoff"] is False
        await backstop._end(world, running)
    asyncio.run(scenario())


@pytest.mark.parametrize("mode", ["running", "paused", "tools_off"])
def test_unmarked_due_task_is_never_hidden_in_companion_chat(world, queue, now, mode, monkeypatch):
    async def scenario():
        relay, running = await chat(world, queue)
        if mode == "paused":
            relay._phase = "paused"
        if mode == "tools_off":
            monkeypatch.setattr(config, "LIVE_TOOLS", False)
        body = await heartbeat()
        assert body["task_due"] is True and body["task_due_handoff"] is False
        assert queue.calls == []
        assert not hasattr(relay, "_dose_asked") and not hasattr(relay, "_medicine_tick")
        await backstop._end(world, running)
    asyncio.run(scenario())


def test_handoff_read_failure_keeps_deployed_task_due(world, queue, now, monkeypatch):
    async def scenario():
        relay, running = await chat(world, queue)
        monkeypatch.setattr(reachy_tasks, "due_medicine_tasks", AsyncMock(side_effect=TimeoutError()))
        body = await heartbeat()
        assert body["task_due"] is True and body["task_due_handoff"] is False
        await backstop._end(world, running)
    asyncio.run(scenario())


@pytest.mark.parametrize("due", [False, True])
def test_no_chat_keeps_deployed_due_answer(queue, now, due, monkeypatch):
    async def scenario():
        queue.task["status"] = "queued" if due else "completed"
        extra_read = AsyncMock(side_effect=AssertionError("No handoff lookup without a companion chat"))
        monkeypatch.setattr(reachy_tasks, "due_medicine_tasks", extra_read)
        body = await heartbeat()
        assert body["task_due"] is due and body["task_due_handoff"] is False
        extra_read.assert_not_awaited()
        assert "handoff" not in await reachy_tasks.task_payload(queue.conn, queue.task)
    asyncio.run(scenario())


@pytest.mark.parametrize("slot", ["absent", "other_conversation", "non_companion", "ending"])
def test_native_start_marks_only_its_own_open_companion_slot(queue, now, slot):
    async def scenario():
        if slot != "absent":
            api_device._live_chats[7] = SimpleNamespace(
                companion=slot != "non_companion", _over_notified=False,
                outcome=object() if slot == "ending" else None,
                conversation_id="different" if slot == "other_conversation" else queue.backend.conversation_id)
        answer = await queue.backend.start_pill_intake_detection(medication_name="Allegra")
        assert answer["state"] == "medicine_visit_queued" and not queue.task["detail"]
    asyncio.run(scenario())


@pytest.mark.parametrize("kind", ["retry_due", "missed_retry", "meal_retry"])
def test_retry_successors_always_start_unmarked(db, kind):
    async def scenario():
        first = await reachy_tasks.enqueue_reachy_task(
            db, 7, task_tests.T0, [101], "upcoming", task_tests.T0 + timedelta(minutes=40))
        held = db.by_id(first)
        held["detail"] = json.dumps({
            "handoff": {"from": "chat", "conversation_id": "accepted-chat", "at": task_tests.T0.isoformat()},
            "retry_due": {"intk_ids": [101], "expires_at": (task_tests.T0 + timedelta(minutes=40)).isoformat()}})
        held["status"] = "completed"
        if kind == "retry_due":
            await reachy_tasks._queue_retry_due(db, held, {})
        elif kind == "meal_retry":
            await reachy_tasks._queue_meal_retry(db, held, {"outcomes": {"101": "meal_not_eaten"}})
        else:
            await reachy_tasks.enqueue_reachy_task(
                db, 7, task_tests.T0, [101], "missed_retry", task_tests.T0 + timedelta(minutes=40))
        successors = [t for t in db.tasks if t["task_id"] != first]
        assert len(successors) == 1 and successors[0]["status"] == "queued"
        assert "handoff" not in json.loads(successors[0]["detail"] or "{}")
    asyncio.run(scenario())
