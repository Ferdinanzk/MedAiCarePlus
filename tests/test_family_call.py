"""Family look in through 小慈's camera (services/family_call.py, routers/family_call.py): the patient's words that close
it, the alert after FAMILY_CALL_AFTER_VISITS visits (once per dose, a private link per contact, the summary only for
contacts with sharing on, no link without a robot that can take calls), and a viewing between a fake family page and a
fake robot: connecting, the camera on as soon as the robot comes (no question) while 小慈 says who is looking in,
nothing reaching either side before the robot comes, the media both ways, the patient closing it, one viewing at a
time, and the page's 404s."""

import asyncio
import json
import sys
import types

import pytest

_asyncpg_stub = types.ModuleType("asyncpg")
_asyncpg_stub.Pool = object
sys.modules.setdefault("asyncpg", _asyncpg_stub)

from app import config  # noqa: E402
from app.services import family_call  # noqa: E402
from app.services.family_call import MIC, TALK, VIDEO  # noqa: E402

LINK = {"link_id": "11111111-1111-1111-1111-111111111111", "u_id": 7, "contact_id": 3, "intk_id": 42,
        "contact_name": "小美", "patient_name": "王奶奶"}


# ── the words ──────────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("text, ends", [("小慈，關掉", True), ("不要看了", True), ("別看我", True), ("好，掛掉吧", True),
                                        ("再見", True), ("拜拜～", True), ("Bye!", True),
                                        ("我很好", False), ("你在哪裡", False), ("", False)])
def test_the_patient_hangs_up(text, ends):
    assert family_call.hangs_up(text) is ends


def test_who_is_calling_is_the_contacts_name():
    assert family_call.caller_words(LINK) == "您的家人小美"
    assert family_call.caller_words({**LINK, "relationship": "family"}) == "您的家人小美"   # a role code, never said
    assert family_call.caller_words({}) == "您的家人"


# ── the alert ──────────────────────────────────────────────────────────────────────────────────────────────────────

class AlertConn:
    """The rows the alert reads, and what it writes."""

    def __init__(self, visits=3, stats="pending", sent_before=False, contacts=None):
        self.visits, self.stats, self.sent_before = visits, stats, sent_before
        self.contacts = contacts if contacts is not None else [
            {"id": 3, "name": "小美", "relationship": "女兒", "line_id": "U3", "share_summary": True},
            {"id": 4, "name": "阿明", "relationship": "兒子", "line_id": "U4", "share_summary": False}]
        self.links = []

    async def fetchrow(self, query, *args):
        if "FROM intake i JOIN medication m" in query:
            return {"intk_id": args[0], "intake_stats": self.stats, "intake_time_stamp": None, "med_name": "降血壓藥"}
        raise AssertionError(query)

    async def fetchval(self, query, *args):
        if query == family_call.VISITS_SQL:
            return self.visits
        if "FROM notification_outbox" in query:
            return self.sent_before
        if 'SELECT name FROM "user"' in query:
            return "王奶奶"
        raise AssertionError(query)

    async def fetch(self, query, *args):
        assert query == family_call.CONTACTS_SQL
        return self.contacts

    async def execute(self, query, *args):
        assert "INSERT INTO family_call_link" in query
        self.links.append(args)


@pytest.fixture
def alerts(monkeypatch):
    sent = []

    async def enqueue(conn, **message):
        sent.append(message)
        return True

    async def can_call(conn, u_id):
        return True

    async def summary(conn, u_id):
        return "今天聊了孫子的事，心情不錯。"

    monkeypatch.setattr(family_call.outbox, "enqueue", enqueue)
    monkeypatch.setattr(family_call, "can_call", can_call)
    monkeypatch.setattr(family_call, "shareable_summary", summary)
    monkeypatch.setattr(config, "FAMILY_CALL_AFTER_VISITS", 3)
    return sent


def test_the_third_visit_without_the_dose_sends_each_contact_a_link_and_the_summary_only_with_sharing(alerts):
    conn = AlertConn()
    assert asyncio.run(family_call.check_doses(conn, 7, [42], "https://example.test")) == 2
    first, second = alerts
    assert (first["kind"], first["priority"], first["dedupe_key"]) == ("family_call", 0, "family_call:42:3")
    text = first["messages"][0]["text"]
    assert "降血壓藥" in text and "提醒3次" in text and "今天聊了孫子的事" in text
    assert "https://example.test/call/" in text and "?openExternalBrowser=1" in text and "小慈的鏡頭" in text
    assert "今天聊了孫子的事" not in second["messages"][0]["text"]   # sharing off for this contact
    assert len(conn.links) == 2
    tokens = [message["messages"][0]["text"].split("/call/")[1].split("?")[0] for message in alerts]
    assert all(family_call.TOKEN_SHAPE.match(token) for token in tokens) and tokens[0] != tokens[1]
    assert [args[4] for args in conn.links] == [family_call.token_hash(token) for token in tokens]   # only hashes kept


@pytest.mark.parametrize("conn", [AlertConn(visits=2), AlertConn(stats="taken"), AlertConn(stats="pending_confirmation"),
                                  AlertConn(sent_before=True), AlertConn(contacts=[])])
def test_no_alert_before_the_third_visit_for_a_dose_taken_or_already_alerted(alerts, conn):
    assert asyncio.run(family_call.check_doses(conn, 7, [42], "https://example.test")) == 0
    assert alerts == [] and conn.links == []


def test_without_a_public_address_or_a_robot_that_can_call_the_alert_goes_without_a_link(alerts, monkeypatch):
    conn = AlertConn()
    asyncio.run(family_call.check_doses(conn, 7, [42], None))
    assert len(alerts) == 2 and conn.links == [] and all("/call/" not in m["messages"][0]["text"] for m in alerts)
    assert all("請直接關心王奶奶" in m["messages"][0]["text"] for m in alerts)

    async def cannot(conn, u_id):
        return False

    monkeypatch.setattr(family_call, "can_call", cannot)
    alerts.clear()
    conn = AlertConn()
    asyncio.run(family_call.check_doses(conn, 7, [42], "https://example.test"))
    assert len(alerts) == 2 and conn.links == []


def test_after_a_visit_is_off_without_the_switch(monkeypatch):
    monkeypatch.setattr(config, "FAMILY_CALL", False)
    family_call.after_visit_soon(7, [42])   # no running loop needed: nothing is scheduled
    assert not family_call._background


# ── the call ───────────────────────────────────────────────────────────────────────────────────────────────────────

class Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


class Side:
    """One WebSocket end (the family page or the robot): the test puts what it sends in `inbox` (None: gone)."""

    def __init__(self):
        self.inbox: asyncio.Queue = asyncio.Queue()
        self.sent, self.closed = [], None

    async def receive(self):
        return await self.inbox.get()

    async def send_json(self, data):
        self.sent.append(data)

    async def send_bytes(self, data):
        self.sent.append(bytes(data))

    async def close(self, code=1000):
        self.closed = code

    def json(self, key="t"):
        return [m for m in self.sent if isinstance(m, dict)]

    def binary(self):
        return [m for m in self.sent if isinstance(m, bytes)]

    def states(self):
        return [m["state"] for m in self.json() if m.get("t") == "state"]


class Listener:
    def __init__(self):
        self.events, self.fed, self.closed = [], 0, False

    def feed(self, pcm, now, *, echo, side):
        self.fed += 1

    def poll(self):
        events, self.events = self.events, []
        return events

    def close(self):
        self.closed = True


class Pool:
    def __init__(self):
        self.executed = []

    def acquire(self):
        return self

    def transaction(self):
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def execute(self, query, *args):
        self.executed.append((query, args))


async def _settle():
    for _ in range(30):
        await asyncio.sleep(0)


@pytest.fixture
def world(monkeypatch):
    w = types.SimpleNamespace(clock=Clock(), pool=Pool(), listener=Listener(), family=Side(), robot=Side(),
                              access=True, enqueued=[])

    async def can_call(conn, u_id):
        return True

    async def enqueue(conn, u_id, call, seconds):
        w.enqueued.append((u_id, call, seconds))
        return "task-1"

    async def listener_factory():
        return w.listener

    async def access(u_id):
        return w.access

    monkeypatch.setattr(family_call, "get_pool", lambda: w.pool)
    monkeypatch.setattr(family_call, "can_call", can_call)
    monkeypatch.setattr(family_call.reachy_tasks, "enqueue_family_call", enqueue)
    monkeypatch.setattr(family_call, "WATCH_SECONDS", 3600.0)   # the test runs the timers itself (call.tick)
    w.issued = []

    def issue(u_id, text, language):   # services/speech_clips.issue: no live voice target unless a test gives one
        w.issued.append((u_id, text, language))
        return w.clip(text) if getattr(w, "clip", None) else None

    monkeypatch.setattr(family_call.speech_clips, "issue", issue)
    family_call.calls.clear()
    w.listener_factory, w.access_check = listener_factory, access
    yield w
    family_call.calls.clear()


async def _ring(w):
    running = asyncio.create_task(family_call.run_family(w.family, dict(LINK), listener_factory=w.listener_factory,
                                                         access=w.access_check, clock=w.clock))
    await _settle()
    return running


async def _answer(w):
    robot = asyncio.create_task(family_call.run_robot(w.robot, {"u_id": 7}))
    w.robot.inbox.put_nowait({"type": "start", "task_id": "task-1"})
    await _settle()
    return robot, family_call.calls[7]


def test_the_camera_goes_on_when_the_robot_comes_carries_both_ways_and_closes_when_the_patient_says_so(world):
    async def scenario():
        family = await _ring(world)
        assert world.family.states() == ["connecting"] and world.enqueued == [
            (7, {"link_id": LINK["link_id"], "caller": "您的家人小美"}, family_call.RING_SECONDS)]
        waiting = family_call.calls[7]
        await waiting.on_family(bytes([TALK]) + b"\x03\x00" * 320)    # before the robot comes: nowhere to go
        await waiting.on_family({"t": "look", "yaw": 1, "pitch": 0})
        robot, call = await _answer(world)
        assert world.robot.json() == [{"type": "announce", "speech_text": "您的家人小美透过我的镜头来看看您喔。"},
                                      {"type": "connect"}]               # no question: the camera goes on at once
        assert world.family.states() == ["connecting", "connected"]
        world.robot.inbox.put_nowait({"type": "said"})                   # the robot still says its line played
        frame = bytes([VIDEO]) + b"\xff\xd8jpeg"
        world.robot.inbox.put_nowait(frame)
        world.robot.inbox.put_nowait(bytes([MIC]) + b"\x02\x00" * 640)
        world.family.inbox.put_nowait(bytes([TALK]) + b"\x03\x00" * 320)
        world.family.inbox.put_nowait({"t": "look", "yaw": 5, "pitch": -0.5})
        await _settle()
        assert world.family.binary() == [frame, bytes([MIC]) + b"\x02\x00" * 640]
        assert b"\x03\x00" * 320 in world.robot.sent                            # the voice, without its type byte
        assert {"type": "look", "yaw": 1.0, "pitch": -0.5} in world.robot.json()
        assert world.listener.fed == 1
        world.listener.events.append({"kind": "segment", "text": "今天天氣很好"})
        await call.tick()
        assert call.state == "connected"
        world.listener.events.append({"kind": "segment", "text": "小慈，關掉"})
        world.clock.now += 1
        await call.tick()
        assert world.robot.json()[-1] == {"type": "end", "speech_text": "好，我把镜头关掉啰。"}
        assert world.family.json()[-1]["state"] == "ended" and world.family.json()[-1]["reason"] == "patient_hangup"
        await asyncio.wait_for(asyncio.gather(family, robot), 2)
        assert 7 not in family_call.calls and world.listener.closed
        assert any("SET outcome" in query and args[1] == "patient_hangup" for query, args in world.pool.executed)

    asyncio.run(scenario())


def test_the_family_member_closes_it_and_xiaoci_tells_the_patient(world):
    async def scenario():
        family = await _ring(world)
        robot, call = await _answer(world)
        world.family.inbox.put_nowait({"t": "hangup"})
        await asyncio.wait_for(asyncio.gather(family, robot), 2)
        assert world.robot.json()[-1] == {"type": "end", "speech_text": "镜头关掉啰。"}
        assert world.family.json()[-1]["state"] == "ended" and world.family.json()[-1]["reason"] == "family_hangup"

    asyncio.run(scenario())


def test_it_ends_at_the_time_limit(world, monkeypatch):
    monkeypatch.setattr(config, "FAMILY_CALL_MAX_MINUTES", 15)

    async def scenario():
        family = await _ring(world)
        robot, call = await _answer(world)
        world.clock.now += 15 * 60 - 1
        await call.tick()
        assert call.state == "connected"
        world.clock.now += 1
        await call.tick()
        await asyncio.wait_for(asyncio.gather(family, robot), 2)
        assert world.family.json()[-1]["reason"] == "max_length"

    asyncio.run(scenario())


def test_no_robot_ends_the_waiting_and_cancels_its_task(world):
    async def scenario():
        family = await _ring(world)
        call = family_call.calls[7]
        world.clock.now += family_call.RING_SECONDS
        await call.tick()
        await asyncio.wait_for(family, 2)
        assert world.family.json()[-1]["reason"] == "no_robot"
        assert any("SET status = 'aborted'" in query for query, args in world.pool.executed)

    asyncio.run(scenario())


def test_one_call_at_a_time_and_a_robot_must_name_the_calls_task(world):
    async def scenario():
        family = await _ring(world)
        other = Side()
        await family_call.run_family(other, dict(LINK), listener_factory=world.listener_factory)
        assert other.states() == ["busy"] and other.closed == 4409
        stranger = Side()
        stranger.inbox.put_nowait({"type": "start", "task_id": "another"})
        await family_call.run_robot(stranger, {"u_id": 7})
        assert stranger.json() == [{"type": "end", "reason": "no_call"}] and stranger.closed == 1000
        world.family.inbox.put_nowait(None)   # the page closed
        await asyncio.wait_for(family, 2)
        assert world.family.json()[-1]["reason"] == "family_left"

    asyncio.run(scenario())


def test_access_withdrawn_ends_a_connected_call(world):
    async def scenario():
        family = await _ring(world)
        robot, call = await _answer(world)
        world.access = False
        world.clock.now += family_call.ACCESS_RECHECK_SECONDS
        await call.tick()
        await asyncio.wait_for(asyncio.gather(family, robot), 2)
        assert world.family.json()[-1]["reason"] == "access_withdrawn"

    asyncio.run(scenario())


def test_a_link_must_be_well_formed_and_the_feature_on(monkeypatch):
    monkeypatch.setattr(config, "FAMILY_CALL", False)
    assert asyncio.run(family_call.open_link("a" * 43)) is None
    monkeypatch.setattr(config, "FAMILY_CALL", True)
    assert asyncio.run(family_call.open_link("short")) is None
    assert asyncio.run(family_call.open_link("../" + "a" * 40)) is None


def test_the_call_page_is_404_without_a_live_link_and_carries_a_strict_policy(monkeypatch):
    from fastapi.testclient import TestClient

    from app.main import app

    async def none(token):
        return None

    async def some(token):
        return dict(LINK)

    monkeypatch.setattr(family_call, "open_link", none)
    client = TestClient(app)
    assert client.get("/call/" + "a" * 43).status_code == 404
    monkeypatch.setattr(family_call, "open_link", some)
    page = client.get("/call/" + "a" * 43)
    assert page.status_code == 200 and "小慈的鏡頭" in page.text and "打開鏡頭" in page.text
    assert "default-src 'none'" in page.headers["content-security-policy"]
    assert page.headers["cache-control"] == "no-store" and page.headers["referrer-policy"] == "no-referrer"


def test_the_tunnel_lets_through_only_the_call_page_and_its_socket():
    from pathlib import Path

    nginx = (Path(__file__).resolve().parent.parent / "scripts" / "line-webhook" / "nginx.conf").read_text(encoding="utf-8")
    assert 'location ~ "^/call/[A-Za-z0-9_-]{43}$"' in nginx
    assert 'location ~ "^/api/call/[A-Za-z0-9_-]{43}/ws$"' in nginx and "proxy_set_header Upgrade $http_upgrade;" in nginx
    assert json.dumps("location / {") and "return 404;" in nginx


def test_xiaocis_lines_carry_their_clip_in_the_live_voice_rendered_while_the_robot_comes(world):
    """Robot app 0.18.0 says a line only from its clip in the live voice (no Matcha): the announce and the last line
    carry one (services/speech_clips.py), and all three lines start rendering when the viewing starts."""
    world.clip = lambda text: {"id": "speech", "key": f"k{len(world.issued)}"}

    async def scenario():
        family = await _ring(world)
        assert [text for _, text, _ in world.issued] == ["您的家人小美透過我的鏡頭來看看您喔。", "好，我把鏡頭關掉囉。",
                                                         "鏡頭關掉囉。"] and {u for u, _, _ in world.issued} == {7}
        robot, call = await _answer(world)
        announce = world.robot.json()[0]
        assert announce["type"] == "announce" and announce["clip"] == {"id": "speech", "key": "k4"}
        assert announce["speech_text"] == "您的家人小美透过我的镜头来看看您喔。"
        world.family.inbox.put_nowait({"t": "hangup"})
        await asyncio.wait_for(asyncio.gather(family, robot), 2)
        end = world.robot.json()[-1]
        assert end["type"] == "end" and end["clip"] == {"id": "speech", "key": "k5"} and end["speech_text"] == "镜头关掉啰。"

    asyncio.run(scenario())
