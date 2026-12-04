"""A completed live chat frees its slot even while the robot's WebSocket close is waiting for an acknowledgement."""

import asyncio

import pytest

from tests.test_live_relay_chat import _begin, _over, world  # noqa: F401 (world is a fixture)
from tests.test_live_safety import safe  # noqa: F401 (safe is a fixture)


@pytest.mark.parametrize("ending", ["goodbye", "risk", "risk_failure", "fallback"])
def test_slot_release_does_not_wait_for_robot_close(safe, ending):
    async def scenario():
        relay, running = await _begin(safe)
        slots = {relay.u_id: relay}
        released = []
        close_entered = asyncio.Event()
        close_allowed = asyncio.Event()
        newer_chat = object()

        def free():
            assert safe.clients[0].closes == 1
            released.append(relay)
            if slots.get(relay.u_id) is relay:   # api_device.conversation_live's identity guard
                del slots[relay.u_id]

        async def close(code=1000):
            close_entered.set()
            await close_allowed.wait()
            safe.robot.closed = code

        async def broken_risk_ending():
            raise OSError("risk wrap-up failed before GPT-Live closed")

        relay.on_over = free
        safe.robot.close = close
        try:
            if ending.startswith("risk"):
                if ending == "risk_failure":
                    relay._end_blocked = broken_risk_ending
                await relay.block("content")
            elif ending == "fallback":
                relay._finish("fallback", "error")
            else:
                relay._finish("end", "goodbye")

            await asyncio.wait_for(close_entered.wait(), 2)
            assert not running.done() and safe.robot.closed is None
            assert safe.clients[0].closes == 1
            if ending == "fallback":
                assert released == [] and slots[relay.u_id] is relay
                assert safe.db.chat()["ended_at"] is None
                assert safe.robot.json("end") == []
                assert safe.robot.json("fallback") == [
                    {"type": "fallback", "reason": "error", "conversation_id": relay.conversation_id}]
            else:
                assert released == [relay] and relay.u_id not in slots
                risk = ending.startswith("risk")
                assert safe.robot.json("end") == [
                    {"type": "end", "reason": "risk" if risk else "goodbye", "risk": risk}]
                if ending != "risk_failure":
                    assert safe.db.chat()["ended_at"] == "now"
                slots[relay.u_id] = newer_chat   # a wake can now reserve the patient's slot
        finally:
            close_allowed.set()
            await _over(safe, running)

        assert safe.robot.closed == 1000
        assert safe.clients[0].closes == 1
        assert released == [relay]   # goodbye (and every other ending) notifies once, including run()'s finally
        if ending == "fallback":
            assert relay.u_id not in slots
        else:
            assert slots[relay.u_id] is newer_chat

    asyncio.run(scenario())
