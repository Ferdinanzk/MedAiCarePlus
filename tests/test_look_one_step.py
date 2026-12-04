"""A look is one describe_view call (17 Nov 2026), and the relay's backstop still answers it when GPT-Live's backend
calls only camera. On 16 Nov 2026 22:54 「你看我穿什麼衣服」 made the backend call camera, then describe_view about 2 s
later. The instructions now send a look straight to describe_view and keep camera for "does the camera work?", so a
backend that reads 「你看得到我嗎」 as such a check and calls camera alone holds only a frame_id and a size: that call
no longer counts as GPT-Live answering the look (tool_intents.TOOLS), and the backstop's describe_view runs (review
of 17 Nov 2026). The harness is tests/test_live_tool_backstop.py's."""

import asyncio

import pytest

from app import config
from app.services import live_session, tool_intents
from tests import test_live_tool_backstop as backstop
from tests.test_live_relay_chat import _live, _reachy, _said, _sound, _step

world = backstop.world   # the harness's fixture, registered in this module too
SAW = "我用相機看了一下：看得到你 一位穿藍色上衣的人坐在桌前。"


@pytest.fixture(autouse=True)
def tools_on(monkeypatch):
    monkeypatch.setattr(config, "LIVE_TOOLS", True)


def test_a_camera_call_alone_is_no_answer_to_a_look():
    assert "camera" not in tool_intents.TOOLS["look"]
    assert tool_intents.TOOLS["look"] == ("describe_view", "identify_medicine", "verify_medication")


def test_a_look_where_gpt_live_calls_only_camera_still_gets_the_backstops_describe_view(world):
    async def scenario():
        backend = backstop.Backend()
        relay, running, link = await backstop._with_tools(world, backend)
        await _live(world, _said("你看得到我嗎"), _sound(), _reachy("我看看喔"))
        world.clients[-1].requested.append("camera")        # the backend checks the camera works, and stops there
        shot = await relay.tools.execute("camera", {})
        assert shot["ok"] and shot["result"]["frame_id"]
        await _step(world, relay, live_session.INTENT_REPLY_GRACE_SECONDS + 0.5)
        assert backend.questions == ["你看得到我嗎"]         # the backstop looked
        assert world.clients[-1].commentaries[-1] == SAW
        late = await relay.tools.execute("describe_view", {"question": "看得到嗎"})   # a late look of the backend's
        assert late["ok"] and backend.questions == ["你看得到我嗎"]   # shares the backstop's run: one vision call
        await backstop._end(world, running)

    asyncio.run(scenario())


def test_the_old_camera_then_describe_view_still_makes_one_look(world):
    async def scenario():
        backend = backstop.Backend()
        relay, running, link = await backstop._with_tools(world, backend)
        await _live(world, _said("你看我穿什麼衣服"), _sound(), _reachy("我看看喔"))
        before = len(world.clients[-1].commentaries)
        world.clients[-1].requested.append("camera")
        await relay.tools.execute("camera", {})
        world.clients[-1].requested.append("describe_view")   # within the grace: GPT-Live answers the look itself
        look = await relay.tools.execute("describe_view", {"question": "你看我穿什麼衣服"})
        assert look["ok"] and look["result"]["answer"] == "看得到你"
        await _step(world, relay, live_session.INTENT_WAIT_SECONDS + 1)
        assert backend.questions == ["你看我穿什麼衣服"] and relay._intent is None   # no second look from the backstop
        assert len(world.clients[-1].commentaries) == before
        await backstop._end(world, running)

    asyncio.run(scenario())
