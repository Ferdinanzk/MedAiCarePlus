"""The GPT-Live agent's tools on the server (services/tool_registry.py): the registry's envelope and validation, and
the care backend against a fake database and fakes of the services it reuses (dose_safety's facts answered by
tests/dose_facts, the monitor registry, the family confirmation request, memory, the outbox, the safety alert);
including the visual medication workflow (get_medication_schedule "now" -> verify_medication ->
start_pill_intake_detection -> get_pill_intake_result -> record_medication_taken) and the multimodal emotion."""

import asyncio
import datetime
import sys
import types
from zoneinfo import ZoneInfo

import pytest

_asyncpg_stub = types.ModuleType("asyncpg")
_asyncpg_stub.Pool = object
sys.modules.setdefault("asyncpg", _asyncpg_stub)

from app.services import (conversation, dose_confirmation, dose_safety, dose_status, gpt_live_config, memory,   # noqa: E402
                          monitor_service, outbox, schedule, tool_registry)
from app.services.tool_registry import ServerCareBackend, ToolError, ToolRegistry, names_match   # noqa: E402
from tests import dose_facts   # noqa: E402

ZONE = ZoneInfo("Asia/Taipei")
MEDS = {10: {"med_name": "Allegra", "schedule_time": {"morning": True, "night": True}, "min_interval_minutes": None,
             "max_daily_doses": None}}


def at(hour, minute=0):
    return datetime.datetime(2026, 10, 12, hour, minute, tzinfo=ZONE)


def intakes():
    return {1: {"med_id": 10, "intake_stats": "taken", "intake_time_stamp": at(8), "actual_intake_time": at(8, 10)},
            2: {"med_id": 10, "intake_stats": "pending", "intake_time_stamp": at(20), "actual_intake_time": None}}


class Transaction:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class Conn:
    def __init__(self, intakes, meds, task_ids=None):
        self.intakes, self.meds, self.task_ids = intakes, meds, task_ids or []
        self.executed = []

    def transaction(self):
        return Transaction()

    def _row(self, intk_id):
        row = self.intakes[intk_id]
        return {"intk_id": intk_id, "med_id": row["med_id"], "med_name": self.meds[row["med_id"]]["med_name"],
                "intake_stats": row["intake_stats"], "intake_time_stamp": row["intake_time_stamp"],
                "actual_intake_time": row.get("actual_intake_time")}

    async def fetchval(self, query, *args):
        if query == dose_status.TASK_SQL:
            return self.task_ids
        if query == tool_registry.NAME_SQL:
            return "阿嬤"
        raise AssertionError(query)

    async def fetchrow(self, query, *args):
        if query == tool_registry.DOSE_SQL:
            if args[1] not in self.intakes:
                return None
            return {**self._row(args[1]), "active": True}
        if query == tool_registry.MEDICINE_SQL:
            med = self.meds.get(args[1])
            return None if med is None else {"med_id": args[1], "med_name": med["med_name"], "active": True}
        raise AssertionError(query)

    async def fetch(self, query, *args):
        ordered = sorted(self.intakes, key=lambda i: (self.intakes[i]["intake_time_stamp"], i))
        if query == dose_status.TODAY_SQL:
            return [{"intk_id": i, "intake_time_stamp": self.intakes[i]["intake_time_stamp"]} for i in ordered]
        if query == tool_registry.DOSES_SQL:
            return [self._row(i) for i in ordered if i in args[1]]
        if query == tool_registry.SCHEDULE_SQL:   # the doses of the local day of args[1]
            day = args[1].astimezone(ZONE).date()
            return [self._row(i) for i in ordered if self.intakes[i]["intake_time_stamp"].astimezone(ZONE).date() == day]
        if query == tool_registry.MEDICINE_TIMES_SQL:
            return [{"med_id": med_id, "med_name": med["med_name"], "schedule_time": med.get("schedule_time")}
                    for med_id, med in self.meds.items()]
        if query == tool_registry.MEDICINES_SQL:
            return [{"med_id": med_id, "med_name": med["med_name"]} for med_id, med in self.meds.items()]
        if query in (tool_registry.EMOTION_HISTORY_SQL, tool_registry.MOOD_HISTORY_SQL):
            return []
        if dose_facts.is_facts(query):
            return dose_facts.rows(args, self.intakes, self.meds)
        raise AssertionError(query)


class Pool:
    def __init__(self, conn):
        self.conn = conn

    def acquire(self):
        pool = self

        class Acquire:
            async def __aenter__(self):
                return pool.conn

            async def __aexit__(self, *exc):
                return False
        return Acquire()


class Robot:
    def __init__(self, report=None):
        self.emotes, self.frames, self.report = [], 0, report

    async def capture_jpeg(self):
        self.frames += 1
        return b"\xff\xd8frame", {"width": 640, "height": 480, "captured_at": 1.0}

    async def emote(self, preset):
        self.emotes.append(preset)
        return {"status": "queued", "preset": preset, "pending_motion_jobs": 1}

    async def emotion(self):
        if isinstance(self.report, Exception):
            raise self.report
        return self.report

    async def dance(self, name, repeat):
        self.emotes.append(f"dance:{name}:{repeat}")
        return {"status": "started", "dance": name or "side_to_side_sway", "repeat": repeat, "replaced": False,
                "available": ["jackson_square", "side_to_side_sway"]}

    async def stop_dance(self):
        self.emotes.append("stop_dance")
        return {"status": "idle"}

    async def express(self, move, posture):
        self.emotes.append(f"express:{move}:{posture}")
        return {"status": "started", "library": "emotion", "move": move, "available": [move]}


class FakeOCR:
    def __init__(self, answer):
        self.answer, self.images = answer, []

    def process_image(self, image_bytes):
        self.images.append(image_bytes)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


def backend(conn=None, **kw):
    conn = conn or Conn(intakes(), MEDS)
    return ServerCareBackend(7, "c-1", None, "zh-TW", pool=lambda: Pool(conn), **kw), conn


def test_registry_preloads_names_without_blocking_and_keeps_them_across_stretches(monkeypatch):
    from app.services import agent_bridge
    from tests.test_live_tools import TARGET, relay

    async def scenario():
        b, conn = backend()
        entered, release = asyncio.Event(), asyncio.Event()
        queries = []

        async def fetch(query, *args):
            queries.append((query, args))
            entered.set()
            await release.wait()
            return [{"med_name": "Amlodipine 氨氯地平（Norvasc）"}]

        monkeypatch.setattr(conn, "fetch", fetch)
        monkeypatch.setattr(agent_bridge, "ServerCareBackend", lambda *args, **kwargs: b)
        monkeypatch.setattr(tool_registry.config, "LIVE_TOOLS", True)
        r = relay()
        first = r._new_client(TARGET, "rules")
        await asyncio.wait_for(entered.wait(), 1)
        assert first.registry is r.tools and not b._medicine_names_task.done()
        assert b.medicine_names == set()
        # A tool learns a new medicine while the initial snapshot is still loading.
        b.medicine_names.add("New medicine")
        release.set()
        await b._medicine_names_task
        second = r._new_client(TARGET, "next stretch")
        assert second.registry is first.registry
        assert b.medicine_names == {"Amlodipine 氨氯地平（Norvasc）", "New medicine"}
        assert queries == [(tool_registry.MEDICINE_NAMES_SQL, (7,))]
        assert "WHERE u_id = $1" in queries[0][0]
        assert "COALESCE(is_active, TRUE)" in queries[0][0]
        assert "archived_at IS NULL" in queries[0][0]
        await r.tools.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("failure", ["connection", "timeout", "close"])
def test_name_preload_failure_or_chat_close_does_not_break_client(monkeypatch, caplog, failure):
    from app.services import agent_bridge
    from tests.test_live_tools import TARGET, relay

    async def scenario():
        b, conn = backend()
        entered = asyncio.Event()

        async def fetch(query, *args):
            entered.set()
            if failure == "connection":
                raise ConnectionError("database unavailable")
            await asyncio.Event().wait()

        monkeypatch.setattr(conn, "fetch", fetch)
        monkeypatch.setattr(agent_bridge, "ServerCareBackend", lambda *args, **kwargs: b)
        monkeypatch.setattr(tool_registry.config, "LIVE_TOOLS", True)
        if failure == "timeout":
            monkeypatch.setattr(tool_registry, "DB_TIMEOUT_SECONDS", 0.01)
        r = relay()
        first = r._new_client(TARGET, "rules")
        task = b._medicine_names_task
        await asyncio.wait_for(entered.wait(), 1)
        if failure == "close":
            await r.tools.close()
            assert task.cancelled()
        else:
            await asyncio.wait_for(task, 1)
            assert b.medicine_names == set()
            assert r._new_client(TARGET, "next stretch").registry is first.registry
            assert any(record.levelname == "WARNING" and "medicine name preload failed" in record.message
                       for record in caplog.records)
            await r.tools.close()

    asyncio.run(scenario())


@pytest.fixture(autouse=True)
def quiet_events(monkeypatch):
    """Family's event messages (dose_event.schedule) are tests/test_medication_events.py's; here they are stubbed."""
    def schedule(u_id, *, delay=0.0, **fields):
        future = asyncio.get_running_loop().create_future()
        future.set_result({"event": fields.get("dedupe"), "video": False, "contacts": 0})
        return future
    monkeypatch.setattr(tool_registry.dose_event, "schedule", schedule)


@pytest.fixture(autouse=True)
def video_consent(monkeypatch):
    """The patient has dose videos on (dose_video.clip_outlook reads it before a request); no frames are buffered."""
    async def enabled(u_id):
        return True
    monkeypatch.setattr(tool_registry.dose_video, "enabled", enabled)
    monkeypatch.setattr(tool_registry.dose_video, "_buffers", {})


@pytest.fixture(autouse=True)
def vision_on(monkeypatch):
    """The vision tools read frames with the OCR's model only with config.LIVE_VISION_CLOUD (one test turns it off)."""
    monkeypatch.setattr(tool_registry.config, "LIVE_VISION_CLOUD", True)


@pytest.fixture
def now(monkeypatch):
    monkeypatch.setattr(schedule, "current_time", lambda: at(20, 15))


@pytest.fixture
def consent_on(monkeypatch):
    async def get_state(u_id):
        return {}
    monkeypatch.setattr(tool_registry.consent_service, "get_state", get_state)
    monkeypatch.setattr(memory, "consent_current", lambda state: True)


class Session:
    def __init__(self):
        self.ended, self.extra_events, self.candidate, self.recorded = False, [], None, None
        self.landmark_fps, self.degraded, self.emotion, self.emotion_occluded = 2.0, True, None, False
        self.emotion_samples, self.identity_status, self.client_type = [], "verified", "reachy"
        self.latest_detector = {"stage": "WAITING_FOR_PEARL", "decision": "none"}

    def public(self):
        return {"identity_status": self.identity_status, "emotion": self.emotion,
                "emotion_occluded": self.emotion_occluded}


@pytest.fixture
def camera(monkeypatch):
    session = Session()
    registry = types.SimpleNamespace(sessions={"s1": session}, by_user={7: "s1"})
    monkeypatch.setattr(monitor_service, "registry", registry)
    return session


# ── the schemas ──

def test_the_seven_tools_are_registered_with_their_arguments():
    by_name = {tool["name"]: tool["parameters"] for tool in gpt_live_config.TOOLS_SCHEMA}
    assert len(gpt_live_config.TOOLS_SCHEMA) == 26 and len(set(by_name)) == 26
    assert by_name["play_emotion"]["properties"]["emotion"]["enum"] == list(gpt_live_config.EMOTION_MOVES)
    assert list(by_name["verify_medication"]["properties"]) == ["expected_medication"]
    assert list(by_name["get_weather"]["properties"]) == ["location"]
    assert list(by_name["recall_memory"]["properties"]) == ["query"]
    assert by_name["dance"]["properties"]["dance"]["enum"] == [*gpt_live_config.DANCES, None]
    assert list(by_name["stop_dance"]["properties"]) == []
    assert list(by_name["describe_view"]["properties"]) == ["question"]
    assert by_name["get_medication_schedule"]["properties"]["time_scope"]["enum"] == ["now", "today", "tomorrow", None]
    assert set(by_name["start_pill_intake_detection"]["properties"]) == {"medication_name", "timeout_seconds"}
    assert list(by_name["get_pill_intake_result"]["properties"]) == ["session_id"]
    assert list(by_name["get_current_emotion"]["properties"]) == []
    assert list(by_name["notify_family"]["properties"]) == ["reason", "severity", "message", "urgency"]
    assert set(by_name["record_medication_taken"]["properties"]) == {"medication_name", "session_id", "medication_id",
                                                                     "patient_confirmed"}
    for name, parameters in by_name.items():   # strict shape: every property listed as required, nulls allowed
        assert set(parameters["required"]) == set(parameters["properties"]), name
        assert parameters["additionalProperties"] is False
    assert set(tool_registry.TIMEOUTS) == set(gpt_live_config.TOOL_NAMES)
    assert tool_registry.TIMEOUTS["get_weather"] == 6.0
    assert ToolRegistry(Robot(), backend()[0])._handlers.keys() == set(gpt_live_config.TOOL_NAMES)


# ── the registry ──

def test_execute_always_answers_an_envelope(monkeypatch):
    async def run():
        registry = ToolRegistry(Robot(), backend()[0])
        unknown = await registry.execute("fly", {})
        not_object = await registry.execute("camera", "x")
        bad_args = await registry.execute("camera", {"zoom": 2})
        tool_error = await registry.execute("trigger_antenna_emote", {"preset": "backflip"})
        nulls = await registry.execute("get_pill_intake_result", {"session_id": None})
        monkeypatch.setitem(tool_registry.TIMEOUTS, "camera", 0.0)

        async def slow():
            await asyncio.sleep(0.2)
        monkeypatch.setattr(registry.robot, "capture_jpeg", slow)
        timeout = await registry.execute("camera", {})
        return unknown, not_object, bad_args, tool_error, nulls, timeout

    unknown, not_object, bad_args, tool_error, nulls, timeout = asyncio.run(run())
    assert unknown == {"ok": False, "tool": "fly", "error": "unknown_tool"}
    assert not_object["error"] == "arguments_must_be_object"
    assert bad_args["error"].startswith("invalid_arguments")
    assert tool_error == {"ok": False, "tool": "trigger_antenna_emote", "error": "invalid_emote_preset"}
    assert nulls["ok"] and nulls["result"]["state"] == "not_started"   # a strict schema's null is "not given"
    assert timeout == {"ok": False, "tool": "camera", "error": "tool_timeout"}


def test_call_due_counts_a_run_while_it_runs_and_for_the_wait_after_it_ends():
    """Any tool run (a lookup too) is owed an answer while it runs and `wait` seconds after; a run that started before
    `after` (a name taken for a sound-alike since) is not (live_session.LiveRelay._answer_due)."""
    async def run():
        now = [100.0]
        registry = ToolRegistry(Robot(), backend()[0], monotonic=lambda: now[0])
        done = asyncio.Event()

        async def get_weather(location=None):
            await done.wait()
            return {"place": location}
        registry._handlers["get_weather"] = get_weather
        seen = [registry.call_due(now[0], 6.0)]                   # nothing ran yet
        lookup = asyncio.create_task(registry.execute("get_weather", {"location": "花蓮"}))
        await asyncio.sleep(0)
        now[0] = 103.0
        seen += [registry.call_due(now[0], 6.0), registry.call_due(now[0], 6.0, after=105.0)]
        now[0] = 100.0 + tool_registry.TIMEOUTS["get_weather"]
        seen.append(registry.call_due(now[0], 6.0))               # still running, but past its own time limit
        ended = now[0]
        done.set()
        assert (await lookup)["ok"]
        now[0] = ended + 5.5
        seen += [registry.call_due(now[0], 6.0), registry.call_due(now[0], 6.0, after=105.0)]
        now[0] = ended + 6.0
        seen.append(registry.call_due(now[0], 6.0))
        return seen

    assert asyncio.run(run()) == [False, True, False, False, True, False, False]


def test_argument_validation_of_the_new_tools():
    async def run():
        registry = ToolRegistry(Robot(), backend()[0])
        return [await registry.execute(name, args) for name, args in (
            ("verify_medication", {"expected_medication": "  "}),
            ("get_medication_schedule", {"time_scope": "next_week"}),
            ("start_pill_intake_detection", {"medication_name": "Allegra", "timeout_seconds": 2}),
            ("record_medication_taken", {"medication_name": None, "session_id": None, "medication_id": None,
                                         "patient_confirmed": True}),
            ("notify_family", {"reason": "mood", "severity": "urgent", "message": "x", "urgency": None}),
            ("notify_family", {"reason": None, "severity": None, "message": "", "urgency": None}))]

    errors = [answer["error"] for answer in asyncio.run(run())]
    assert errors == ["expected_medication_required", "invalid_time_scope", "timeout_seconds_out_of_range",
                      "medication_name_or_id_required", "invalid_notification_severity",
                      "notification_message_required"]


def test_camera_and_emote_go_to_the_robot_and_identify_reuses_a_fresh_frame(now):
    async def run():
        robot = Robot()
        b, _ = backend(ocr=FakeOCR({"medications": [{"med_name": "allegra"}]}))
        registry = ToolRegistry(robot, b, clock=lambda: 100.0)
        shot = await registry.execute("camera", {})
        emote = await registry.execute("trigger_antenna_emote", {"preset": "curious_tilt"})
        found = await registry.execute("identify_medicine", {"expected_name": "Allegra"})
        return robot, shot, emote, found

    robot, shot, emote, found = asyncio.run(run())
    assert shot["ok"] and shot["result"]["frame_id"] and shot["result"]["bytes"] == 7
    assert emote["result"] == {"status": "queued", "preset": "curious_tilt", "pending_motion_jobs": 1}
    assert robot.frames == 1   # the frame was fresh: identify_medicine took no new one
    result = found["result"]
    assert result["result"] == "match" and result["medication_id"] == "med-10"
    assert result["consistent_with_expected"] is True and result["prescription_verified"] is False
    assert result["frame_id"] == shot["result"]["frame_id"]


def test_identify_medicine_is_uncertain_without_a_readable_label(now):
    async def run():
        b, _ = backend(ocr=FakeOCR({"med_name": "N/A", "medications": []}))
        nothing = await b.identify_medicine(b"jpeg", None)
        b, _ = backend(ocr=FakeOCR({"medications": [{"med_name": "Metformin"}]}))
        other = await b.identify_medicine(b"jpeg", "Allegra")

        class Failure(Exception):
            code = "ocr_incomplete_schedule"
        b, _ = backend(ocr=FakeOCR(Failure()))
        failed = await b.identify_medicine(b"jpeg", None)
        return nothing, other, failed

    nothing, other, failed = asyncio.run(run())
    assert nothing["result"] == "no_label_read" and nothing["medication_id"] is None
    assert other["result"] == "uncertain" and other["consistent_with_expected"] is False
    assert other["names_read"] == ["Metformin"]
    assert failed == {"result": "uncertain", "reason": "ocr_incomplete_schedule", "names_read": [],
                      "medication_id": None, "consistent_with_expected": None}


# ── verify_medication ──

def test_names_match_by_label_text_only():
    assert names_match("Allegra", "ALLEGRA 60 mg") and names_match("allegra 60mg", "Allegra")
    assert names_match("普拿疼", "普拿疼 500mg") and not names_match("Allegra", "Metformin")
    assert not names_match("A", "Allegra")   # too short to be evidence


def test_verify_medication_matches_the_expected_medicine_from_label_text(now):
    async def run():
        robot = Robot()
        b, _ = backend(ocr=FakeOCR({"medications": [{"med_name": "Allegra 60mg"}]}))
        registry = ToolRegistry(robot, b, clock=lambda: 100.0)
        return await registry.execute("verify_medication", {"expected_medication": "Allegra"})

    answer = asyncio.run(run())["result"]
    assert answer["result"] == "match" and answer["reason"] == "label_names_match"
    assert answer["evidence"] == {"type": "label_text", "names_read": ["Allegra 60mg"], "colour_or_shape_used": False}
    assert answer["medication_id"] == "dose-2" and answer["dose_status"] == "pending_allowed"
    assert answer["prescribed"] is True and answer["medication_name"] == "Allegra" and answer["frame_id"]


def test_verify_medication_says_no_match_or_uncertain(now):
    async def run():
        b, _ = backend(ocr=FakeOCR({"medications": [{"med_name": "Metformin 500mg"}]}))
        no_match = await b.verify_medication(b"jpeg", "Allegra")
        b, _ = backend(ocr=FakeOCR({"medications": [], "med_name": "N/A"}))
        bare_pill = await b.verify_medication(b"jpeg", "Allegra")
        b, _ = backend(ocr=None)
        monkey = tool_registry.ServerCareBackend._read_labels

        async def unavailable(self, jpeg):
            return [], "ocr_unavailable"
        tool_registry.ServerCareBackend._read_labels = unavailable
        try:
            off = await b.verify_medication(b"jpeg", "Allegra")
        finally:
            tool_registry.ServerCareBackend._read_labels = monkey
        return no_match, bare_pill, off

    no_match, bare_pill, off = asyncio.run(run())
    assert no_match["result"] == "no_match" and no_match["evidence"]["names_read"] == ["Metformin 500mg"]
    assert bare_pill["result"] == "uncertain" and bare_pill["reason"] == "no_label_text_read"
    assert off["result"] == "uncertain" and off["reason"] == "ocr_unavailable"
    for answer in (no_match, bare_pill, off):
        assert answer["evidence"]["colour_or_shape_used"] is False and answer["medication_id"] is None


# ── medication ──

@pytest.fixture
def native_visit(monkeypatch):
    from app.services import demo_medicine, reachy_tasks, visits

    class NativeConn(Conn):
        task_id = "00000000-0000-0000-0000-000000000021"
        task_status = "queued"
        queued_ids = [2]

        locked_status = None

        async def fetch(self, query, *args):
            if query.startswith("SELECT intk_id, intake_stats, intake_time_stamp FROM intake"):
                assert args == (7, [2]) and query.endswith("FOR UPDATE")
                return [{"intk_id": 2, "intake_stats": self.locked_status or self.intakes[2]["intake_stats"],
                         "intake_time_stamp": self.intakes[2]["intake_time_stamp"]}]
            return await super().fetch(query, *args)

        async def fetchrow(self, query, *args):
            if query.startswith("SELECT intk_ids, status, not_before FROM reachy_task"):
                assert args == (self.task_id,)
                return {"intk_ids": self.queued_ids, "status": self.task_status, "not_before": None}
            return await super().fetchrow(query, *args)

        async def execute(self, query, *args):
            self.executed.append((query, args))

    conn = NativeConn(intakes(), MEDS)
    calls = []
    expiry = at(21)

    async def expires(c, user, why, start, slot=None, until=None):
        assert c is conn and user == 7 and slot == at(20) and start == at(20, 15)
        assert why == "agreed_in_chat" and until is None
        return expiry

    async def enqueue(c, user, slot, ids, reason, until, **kwargs):
        assert c is conn and user == 7 and slot == at(20)
        assert reason == "manual" and until == expiry
        assert kwargs == {"at": at(20, 15), "not_before": None, "detail": None}
        calls.append(("enqueue", list(ids)))
        return conn.task_id

    async def begin(c, task_id):
        assert c is conn and task_id == conn.task_id
        calls.append(("begin", task_id))

    monkeypatch.setattr(visits, "useful_until", expires)
    monkeypatch.setattr(reachy_tasks, "enqueue_reachy_task", enqueue)
    monkeypatch.setattr(demo_medicine, "begin", begin)
    return backend(conn, native_medication_visit=True)[0], conn, calls


@pytest.mark.parametrize("name", [None, "Allegra"])
def test_companion_medicine_request_queues_native_visit_without_chat_watch_or_intake_record(now, native_visit, name):
    b, conn, calls = native_visit
    answer = asyncio.run(b.start_pill_intake_detection(medication_name=name))
    assert answer["state"] == "medicine_visit_queued" and answer["intk_ids"] == [2]
    assert calls == [("enqueue", [2]), ("begin", conn.task_id)]
    assert b._watch is None and conn.executed == [] and conn.intakes == intakes()


@pytest.mark.parametrize("status", ["taken", "pending_confirmation", "skipped"])
def test_companion_request_never_reopens_closed_or_family_pending_dose(now, native_visit, status):
    b, conn, calls = native_visit
    conn.intakes[2]["intake_stats"] = status
    answer = asyncio.run(b.start_pill_intake_detection(medication_name="Allegra"))
    assert answer["state"] == "not_started" and answer["status"] == status
    assert calls == [] and conn.executed == [] and conn.intakes[2]["intake_stats"] == status


def test_companion_request_with_unknown_medicine_does_not_start_another_dose(now, native_visit):
    b, conn, calls = native_visit
    answer = asyncio.run(b.start_pill_intake_detection(medication_name="Unknown medicine"))
    assert answer["state"] == "not_started" and answer["status"] == "none" and calls == []


@pytest.mark.parametrize("name", [None, "Allegra"])
def test_refused_native_start_preserves_reason_and_allowed_time(native_visit, monkeypatch, name):
    b, conn, calls = native_visit
    conn.task_ids = [2]  # this chat is checking the upcoming slot, not the morning dose already taken
    b.task_id = conn.task_id
    monkeypatch.setattr(schedule, "current_time", lambda: at(17))
    answer = asyncio.run(b.start_pill_intake_detection(medication_name=name))
    assert answer["state"] == "not_started" and answer["status"] == "refused_not_due"
    assert answer["reason"] == "dose_not_due_yet"
    assert answer["scheduled_time"] == at(20).isoformat()
    assert answer["next_allowed_time"] == answer["due_from"] == at(18).isoformat()
    due = asyncio.run(b.check_medication_due())
    assert due["doses"][0]["next_allowed_time"] == due["next_allowed_time"] == at(18).isoformat()
    assert calls == [] and conn.executed == []


def test_named_alias_selects_only_that_medicine_even_with_another_due(now, native_visit):
    b, conn, calls = native_visit
    conn.meds = {**MEDS, 11: {**MEDS[10], "med_name": "Metformin 二甲雙胍（Glucophage）"}}
    conn.intakes[3] = {**conn.intakes[2], "med_id": 11}
    answer = asyncio.run(b.start_pill_intake_detection(medication_name="Allegra"))
    assert answer["intk_ids"] == [2] and calls[0] == ("enqueue", [2])


def test_named_not_due_never_substitutes_another_due_medicine(now, native_visit):
    b, conn, calls = native_visit
    conn.meds = {**MEDS, 11: {**MEDS[10], "med_name": "Amlodipine 氨氯地平（Norvasc）"}}
    conn.intakes[3] = {**conn.intakes[2], "med_id": 11, "intake_time_stamp": at(23)}
    answer = asyncio.run(b.start_pill_intake_detection(medication_name="氨氯地平"))
    assert answer["state"] == "not_started" and answer["status"] == "refused_not_due"
    assert answer["medication_name"] == conn.meds[11]["med_name"]
    assert answer["next_allowed_time"] == at(21).isoformat() and calls == []


def test_companion_request_rechecks_safety_when_enqueuing(now, native_visit, monkeypatch):
    from app.services import reachy_tasks
    b, conn, calls = native_visit

    async def refused(*args, **kwargs):
        error = schedule.DoseRefused("Changed while the request was running", intk_id=2)
        error.detail = "dose_too_soon"
        raise error

    monkeypatch.setattr(reachy_tasks, "enqueue_reachy_task", refused)
    answer = asyncio.run(b.start_pill_intake_detection(medication_name="Allegra"))
    assert answer["state"] == "not_started" and answer["result"] == "refused_too_soon"
    assert calls == [] and conn.executed == []


@pytest.mark.parametrize("status", ["taken", "pending_confirmation"])
def test_companion_request_rechecks_locked_dose_state_before_queueing(now, native_visit, status):
    b, conn, calls = native_visit
    conn.locked_status = status
    answer = asyncio.run(b.start_pill_intake_detection())
    assert answer["state"] == "not_started" and answer["status"] == status and calls == []


def test_companion_request_for_its_held_dose_uses_existing_retry_handoff(now, native_visit):
    b, conn, calls = native_visit
    b.task_id, conn.task_ids, conn.task_status = conn.task_id, [2], "in_progress"
    answer = asyncio.run(b.start_pill_intake_detection())
    assert answer["state"] == "medicine_visit_queued" and calls[0] == ("enqueue", [2])
    assert len(conn.executed) == 1 and "retry_due" in conn.executed[0][0]
    assert conn.executed[0][1] == (conn.task_id, [2], at(21).isoformat())
    assert conn.intakes == intakes() and b._watch is None


@pytest.mark.parametrize("mismatch", ["dose", "held_task"])
def test_companion_request_does_not_claim_handoff_when_another_task_holds_the_slot(now, native_visit, mismatch):
    b, conn, calls = native_visit
    if mismatch == "dose":
        conn.queued_ids = [1]
    else:
        conn.task_status = "in_progress"
    with pytest.raises(ToolError, match="medicine_slot_busy"):
        asyncio.run(b.start_pill_intake_detection())
    assert calls == [("enqueue", [2])] and conn.executed == []


def test_check_medication_due_names_the_slots_dose_judged_by_overdose_protection(now):
    b, _ = backend()
    answer = asyncio.run(b.check_medication_due())
    assert answer["status"] == "pending_allowed" and answer["medication_id"] == "dose-2"
    assert answer["medication_name"] == "Allegra" and answer["last_taken_time"] is None
    assert [d["status"] for d in answer["doses"]] == ["pending_allowed"]   # 20:15: the 20:00 slot only


def test_get_medication_schedule_now_and_today(now):
    b, _ = backend()
    now_ = asyncio.run(b.get_medication_schedule("now"))
    assert now_["time_scope"] == "now" and now_["anything_due"] is True
    assert [(d["medication_id"], d["medication_name"]) for d in now_["due_now"]] == [("dose-2", "Allegra")]
    assert now_["status"] == "pending_allowed" and now_["medication_name"] == "Allegra"
    today = asyncio.run(b.get_medication_schedule("today"))
    assert today["time_scope"] == "today" and today["date"] == "2026-10-12"
    assert [(d["medication_id"], d["status"]) for d in today["doses"]] == [("dose-1", "taken"),
                                                                         ("dose-2", "pending_allowed")]
    assert today["doses"][0]["taken_time"] == "2026-10-12T08:10:00+08:00"
    default = asyncio.run(ToolRegistry(Robot(), b).execute("get_medication_schedule", {"time_scope": None}))
    assert default["result"]["time_scope"] == "today"


def test_get_medication_schedule_tomorrow_and_the_medicine_list(now):
    """18 Oct 2026: a patient whose medicine was added in the evening asked 「明天要吃什麼藥」, and Reachy could only say
    it sees today. 'tomorrow' lists tomorrow's doses as scheduled, and the answers list the patient's active medicines
    with their daily times, even when no dose is due today."""
    doses = intakes()
    doses[3] = {"med_id": 10, "intake_stats": "pending", "intake_time_stamp": at(8) + datetime.timedelta(days=1),
                "actual_intake_time": None}
    b, _ = backend(Conn(doses, MEDS))
    tomorrow = asyncio.run(b.get_medication_schedule("tomorrow"))
    assert tomorrow["time_scope"] == "tomorrow" and tomorrow["date"] == "2026-10-13"
    assert [(d["medication_id"], d["status"], d["scheduled_time"]) for d in tomorrow["doses"]] == [
        ("dose-3", "scheduled", "2026-10-13T08:00:00+08:00")]
    assert tomorrow["medicines"] == [{"medication_name": "Allegra", "daily_times": ["08:00", "20:00"],
                                       "weekdays": None, "schedule_configured": True}]
    today = asyncio.run(b.get_medication_schedule("today"))
    assert [d["medication_id"] for d in today["doses"]] == ["dose-1", "dose-2"]
    assert today["medicines"] == tomorrow["medicines"]
    via_tool = asyncio.run(ToolRegistry(Robot(), b).execute("get_medication_schedule", {"time_scope": "tomorrow"}))
    assert via_tool["result"]["time_scope"] == "tomorrow"


def test_verify_prescription_takes_dose_and_medicine_ids(now):
    b, _ = backend()
    dose = asyncio.run(b.verify_prescription("dose-2"))
    med = asyncio.run(b.verify_prescription("med-10"))
    missing = asyncio.run(b.verify_prescription("dose-99"))
    assert dose["verified"] and dose["med_name"] == "Allegra" and dose["status"] == "pending"
    assert med == {"medication_id": "med-10", "verified": True, "med_name": "Allegra", "reason": None}
    assert missing == {"medication_id": "dose-99", "verified": False, "reason": "not_this_patients"}
    with pytest.raises(ToolError, match="invalid_medication_id"):
        asyncio.run(b.verify_prescription("pill"))


# ── pill intake ──

def test_intake_detection_watches_the_patients_camera_session_for_a_medicine(now, camera):
    clock = [100.0]
    b, _ = backend(monotonic=lambda: clock[0])
    started = asyncio.run(b.start_pill_intake_detection(30, "Allegra"))
    session_id = started["session_id"]
    assert started["state"] == "watching" and started["result"] == "still_monitoring"
    assert started["medication_name"] == "Allegra" and started["medication_id"] == "dose-2"
    assert started["medication_known"] is True and started["camera_fps"] == 2.0 and started["degraded"] is True

    watching = asyncio.run(b.get_pill_intake_result(session_id))
    assert watching["result"] == "still_monitoring" and watching["state"] == "watching"
    assert watching["medication_id"] == "dose-2" and watching["evidence"] == {}
    with pytest.raises(ToolError, match="unknown_session"):
        asyncio.run(b.get_pill_intake_result("other"))

    camera.latest_detector = {"stage": "AT_MOUTH", "decision": "none", "hand_near_mouth": True, "mouth_open": False,
                              "evidence": {"approach": {"avg_approach_norm": 0.05}}}
    camera.candidate = {"confidence": 0.42, "decision": "uncertain",
                        "evidence": {"approach": {"avg_approach_norm": 0.06}, "contact": {"peak_mouth_contact": 0.9},
                                     "dwell": {"dwell": 4}, "withdrawal": {"withdrew_enough": True},
                                     "trajectory": {"trajectory_contribution": 0.12}, "event_style": "pinch"}}
    uncertain = asyncio.run(b.get_pill_intake_result(session_id))
    assert uncertain["result"] == "uncertain" and uncertain["state"] == "candidate"
    assert uncertain["confidence"] == 0.42 and uncertain["recorded"] is False
    assert set(uncertain["evidence"]) == {"approach", "contact", "dwell", "withdrawal", "trajectory", "event_style"}
    assert uncertain["detector"] == {"stage": "AT_MOUTH", "decision": "none", "hand_near_mouth": True,
                                     "mouth_open": False}

    camera.extra_events.append({"decision": "confirmed", "confidence": 0.81, "evidence": {"dwell": {"dwell": 6}}})
    taken = asyncio.run(b.get_pill_intake_result(session_id))
    assert taken["result"] == "taken" and taken["state"] == "hand_to_mouth_seen" and taken["confidence"] == 0.81
    assert taken["evidence"] == {"dwell": {"dwell": 6}} and taken["recorded"] is False

    camera.recorded = {"detector_score": 0.9}
    recorded = asyncio.run(b.get_pill_intake_result(session_id))
    assert recorded["result"] == "taken" and recorded["state"] == "recorded" and recorded["recorded"] is True

    camera.recorded, camera.extra_events, camera.candidate = None, [], None
    clock[0] = 140.0
    not_taken = asyncio.run(b.get_pill_intake_result(session_id))
    assert not_taken["result"] == "not_taken" and not_taken["state"] == "timeout"
    assert not_taken["confidence"] == 0.0 and not_taken["seconds_watched"] == 40.0


def test_a_watch_counts_as_unreported_until_its_reading_goes_to_family(now, camera):
    """The chat's end reports such a watch to family as unresolved, so the Reachy card's End conversation waits for it
    (live_session.LiveRelay.medicine_busy); a watch whose reading went to family no longer holds it."""
    async def run():
        clock = [100.0]
        b, _ = backend(monotonic=lambda: clock[0])
        registry = ToolRegistry(Robot(), b)
        assert not registry.watch_unreported()                            # no watch
        started = await b.start_pill_intake_detection(30, "Allegra")
        assert registry.watch_unreported()                                # watching: family told nothing yet
        clock[0] = 140.0
        assert (await b.get_pill_intake_result(started["session_id"]))["result"] == "not_taken"   # reported
        assert registry.watching() and not registry.watch_unreported()    # still open; family have its reading

    asyncio.run(run())


def test_a_watch_nobody_polls_again_stops_holding_the_end_once_its_window_is_long_over(now, camera, monkeypatch):
    """GPT-Live's last get_pill_intake_result said still_monitoring, then the patient went quiet and the companion
    paused GPT-Live: nothing asks for the watch's result again. It holds the Reachy card's End conversation only until
    WATCH_STALE_GRACE_SECONDS after its window; the chat's end still reports it to family as unresolved (close)."""
    reports = []

    def schedule(u_id, *, delay=0.0, **fields):
        reports.append(fields["kind"])
        future = asyncio.get_running_loop().create_future()
        future.set_result({"event": fields.get("dedupe"), "video": False, "contacts": 0})
        return future

    monkeypatch.setattr(tool_registry.dose_event, "schedule", schedule)

    async def run():
        clock = [100.0]
        b, _ = backend(monotonic=lambda: clock[0])
        registry = ToolRegistry(Robot(), b, monotonic=lambda: clock[0])
        started = await b.start_pill_intake_detection(30, "Allegra")
        clock[0] = 102.0
        assert (await b.get_pill_intake_result(started["session_id"]))["result"] == "still_monitoring"
        clock[0] = 130.0 + tool_registry.WATCH_STALE_GRACE_SECONDS    # the window ended 15 s ago: still held
        assert registry.watch_unreported()
        clock[0] += 0.1
        assert registry.watching() and not registry.watch_unreported()
        clock[0] = 3700.0                                                 # an hour on: still not held
        assert not registry.watch_unreported() and reports == []
        await registry.close()
        assert reports == ["unresolved"]                                  # family hear of it at the chat's end

    asyncio.run(run())


def test_intake_detection_without_a_known_medicine_or_a_camera_session(now, monkeypatch, camera):
    b, _ = backend()
    started = asyncio.run(b.start_pill_intake_detection(30, "Vitamin C"))
    assert started["medication_known"] is False and started["medication_id"] is None
    monkeypatch.setattr(monitor_service, "registry", types.SimpleNamespace(sessions={}, by_user={}))
    assert asyncio.run(b.get_pill_intake_result(started["session_id"]))["state"] == "no_camera_session"
    b, _ = backend()
    assert asyncio.run(b.get_pill_intake_result()) == {"result": "not_taken", "state": "not_started",
                                                        "confidence": None, "recorded": False, "evidence": {}}
    with pytest.raises(ToolError, match="no_camera_session"):
        asyncio.run(b.start_pill_intake_detection(30))


def test_detector_evidence_is_the_json_safe_subset_of_a_detector_result():
    result = {"avg_approach_norm": 0.0512345, "approach_std_norm": 0.02, "peak_mouth_contact": 0.95,
              "in_mouth_zone_occurred": True, "dwell": 5, "withdrew_enough": True, "partial_withdrawal_seen": False,
              "trajectory_contribution": 0.12, "dwell_contribution": 0.1, "event_style": "pinch",
              "mouth_open_allowed": None, "unrelated": object()}
    evidence = monitor_service.detector_evidence(result)
    assert evidence == {"approach": {"avg_approach_norm": 0.0512, "approach_std_norm": 0.02},
                        "contact": {"peak_mouth_contact": 0.95, "in_mouth_zone_occurred": True},
                        "dwell": {"dwell": 5.0}, "withdrawal": {"withdrew_enough": True, "partial_withdrawal_seen": False},
                        "trajectory": {"trajectory_contribution": 0.12, "dwell_contribution": 0.1},
                        "event_style": "pinch"}
    assert monitor_service.detector_evidence(None) == {} and monitor_service.detector_evidence({}) == {}


# ── record_medication_taken ──

def test_record_medication_taken_stores_the_detectors_result_and_asks_family(now, camera, monkeypatch):
    asked = []

    async def create(conn, *, u_id, task_id, intk_ids, source, evidence, started_at=None):
        asked.append((u_id, task_id, intk_ids, source, evidence, started_at))
        return "req-1"
    monkeypatch.setattr(dose_confirmation, "create", create)
    b, _ = backend(monotonic=lambda: 100.0)
    started = asyncio.run(b.start_pill_intake_detection(30, "Allegra"))
    camera.extra_events.append({"decision": "confirmed", "confidence": 0.81, "evidence": {"dwell": {"dwell": 6}}})
    answer = asyncio.run(b.record_medication_taken(medication_name="Allegra", session_id=started["session_id"]))
    assert answer == {"status": "pending_confirmation", "medication_id": "dose-2", "medication_name": "Allegra",
                      "request_id": "req-1", "family_asked": True, "recorded_at": "2026-10-12T20:15:00+08:00",
                      "session_id": started["session_id"], "detector_result": "taken", "detector_confidence": 0.81,
                      "source": "degraded", "video": "none:no_frames"}   # no buffered frames: no clip, and why
    u_id, task_id, ids, source, evidence, started_at = asked[0]
    assert (u_id, task_id, ids, source, started_at) == (7, None, [2], "degraded", at(20, 15))
    assert evidence["session_id"] == started["session_id"] and evidence["detector_result"] == "taken"
    assert evidence["confidence"] == 0.81 and evidence["detector_evidence"] == {"dwell": {"dwell": 6}}
    assert evidence["recorded_at"] == "2026-10-12T20:15:00+08:00" and evidence["patient_confirmed"] is False
    assert evidence["landmark_fps"] == 2.0 and evidence["degraded"] is True
    assert evidence["video"] == "none:no_frames"   # the request itself says it comes without a video


def test_record_medication_taken_with_the_patients_word_and_a_dose_id(now, monkeypatch):
    asked = []

    async def create(conn, *, u_id, task_id, intk_ids, source, evidence, started_at=None):
        asked.append((intk_ids, source, evidence["patient_confirmed"], evidence["session_id"]))
        return "req-2"
    monkeypatch.setattr(dose_confirmation, "create", create)
    b, _ = backend()
    answer = asyncio.run(b.record_medication_taken("dose-2", True))
    assert answer["status"] == "pending_confirmation" and answer["source"] == "patient_claim"
    assert asked == [([2], "patient_claim", True, None)]
    by_medicine = asyncio.run(b.record_medication_taken("med-10", True))
    assert by_medicine["medication_id"] == "dose-2"
    with pytest.raises(ToolError, match="medicine_not_found_today"):
        asyncio.run(b.record_medication_taken(medication_name="Vitamin C", patient_confirmed=True))
    with pytest.raises(ToolError, match="not_this_patients_dose"):
        asyncio.run(b.record_medication_taken("dose-99", True))


def test_without_the_patients_word_the_detector_must_be_sure(now, camera):
    async def run():
        b, _ = backend(monotonic=lambda: 100.0)
        registry = ToolRegistry(Robot(), b)
        nothing = await registry.execute("record_medication_taken", {"medication_id": "dose-2",
                                                                     "patient_confirmed": False})
        started = await registry.execute("start_pill_intake_detection", {"medication_name": "Allegra",
                                                                         "timeout_seconds": None})
        camera.candidate = {"confidence": 0.42, "decision": "uncertain"}
        weak = await registry.execute("record_medication_taken", {"medication_name": "Allegra",
                                                                  "session_id": started["result"]["session_id"]})
        return nothing, weak

    nothing, weak = asyncio.run(run())
    assert nothing == {"ok": False, "tool": "record_medication_taken",
                       "error": "dose_not_confirmed_by_patient_or_detector"}
    assert weak["error"] == "dose_not_confirmed_by_patient_or_detector"


def test_a_refused_or_already_taken_dose_is_reported_never_recorded(now, monkeypatch):
    class Refused(schedule.DoseRefused):
        def __init__(self):
            Exception.__init__(self, "dose_too_soon")

    alerts = []

    async def create(conn, **kw):
        raise Refused()

    async def alert_after(refused):
        alerts.append(refused)
    monkeypatch.setattr(dose_confirmation, "create", create)
    monkeypatch.setattr(dose_safety, "alert_after", alert_after)
    monkeypatch.setattr(dose_safety, "refusal_body", lambda r: {"detail": "dose_too_soon", "reply": "太快了"})
    b, _ = backend()
    answer = asyncio.run(b.record_medication_taken("dose-2", True))
    assert answer == {"status": "refused", "medication_id": "dose-2", "medication_name": "Allegra",
                      "reason": "dose_too_soon", "reply": "太快了", "family_asked": False, "family_notified": "queued"}
    assert len(alerts) == 1

    async def nothing_open(conn, **kw):
        raise dose_confirmation.NothingToConfirm("No pending or missed dose to confirm")
    monkeypatch.setattr(dose_confirmation, "create", nothing_open)
    answer = asyncio.run(b.record_medication_taken("dose-1", True))
    assert answer["status"] == "already_taken" and answer["family_asked"] is False


# ── emotion ──

ROBOT_REPORT = {"available": True, "active": False,
                "fused": {"top": "sad", "confidence": 0.61, "probabilities": {"sad": 0.61, "neutral": 0.39},
                          "used": {"face": 0.5, "speech": 0.3, "text": 0.2}, "age_seconds": 12.0},
                "branches": {"face": True, "speech": True, "text": True},
                "fer": {"status": "scored"}, "ser": {"status": "ok", "top": "sad", "confidence": 0.7},
                "ter": {"status": "stale"}}


def test_current_emotion_fuses_the_robots_report_with_the_servers_face(camera):
    camera.emotion = {"detected": True, "emotion_type": "Sad", "emotion_score": 0.7,
                      "probabilities": {"sad": 0.7, "happy": 0.3}, "error": None, "source": "server"}

    async def run():
        with_robot = await ToolRegistry(Robot(ROBOT_REPORT), backend(monotonic=lambda: 50.0)[0]).execute(
            "get_current_emotion", {})
        without = await ToolRegistry(Robot(ToolError("robot_did_not_answer")),
                                     backend(monotonic=lambda: 50.0)[0]).execute("get_current_emotion", {})
        return with_robot["result"], without["result"]

    fused, face_only = asyncio.run(run())
    assert fused["available"] and fused["source"] == "robot_multimodal"
    assert fused["fused"]["top"] == "sad" and fused["fused"]["confidence"] == 0.61
    assert fused["modalities"] == ["face", "speech", "text"]
    assert fused["ser"] == {"status": "ok", "top": "sad", "confidence": 0.7} and fused["ter"] == {"status": "stale"}
    assert fused["fer"]["server"]["top"] == "sad" and fused["fer"]["robot"] == {"status": "scored"}
    assert face_only["source"] == "server_multimodal" and face_only["modalities"] == ["face"]
    assert face_only["fused"]["used"] == {"face": 1.0} and face_only["ser"] == {"status": "robot_unavailable"}
    assert face_only["fused"]["top"] == "sad" and face_only["fused"]["confidence"] == 0.7
    assert face_only["voice"] is None and face_only["words"] is None           # no live relay behind this backend


def test_current_emotion_without_a_face_or_a_robot_is_unavailable(camera):
    b, _ = backend(monotonic=lambda: 50.0)
    answer = asyncio.run(b.get_current_emotion(None))
    assert answer["available"] is False and answer["fused"] is None and answer["modalities"] == []
    assert answer["fer"]["server"]["reason"] == "no_uncovered_face_lately"
    camera.emotion_samples = [(40.0, {"happy": 0.8, "sad": 0.2}, False, "server")]
    mean = asyncio.run(b.get_current_emotion({"available": False, "error": "no_emotion_engine"}))
    assert mean["source"] == "server_multimodal" and mean["fused"]["top"] == "happy"
    assert mean["fer"]["server"]["basis"] == "mean_last_30s" and mean["fer"]["server"]["samples"] == 1


WEAK_SAD = {"sad": 0.46, "neutral": 0.40, "happy": 0.04, "fear": 0.03, "angry": 0.03, "surprise": 0.02, "disgust": 0.02}
SAD_VOICE = {"probs": {"sad": 0.6, "worried": 0.0, "happy": 0.0, "angry": 0.0, "neutral": 0.4, "other": 0.0},
             "top": "sad", "confidence": 0.6, "seconds": 2.0, "snr_db": 25.0, "at": 47.0, "utterance": 3}


def test_without_the_robots_report_the_server_pools_its_face_voice_and_words(camera):
    """16 Nov 2026: the robot's voice and text models never run in a chat, so the tool's answer was the face alone;
    now the server's own voice reading and the patient's words join it (affect.fuse), source server_multimodal."""
    camera.emotion_samples = [(40.0 + i, WEAK_SAD, False, "server") for i in range(10)]   # 10 uncovered faces
    b, _ = backend(monotonic=lambda: 50.0)
    context = {"voice": SAD_VOICE, "voice_age": 3.0, "words": None, "words_age": None}
    b.mood_context = lambda: context
    pooled = asyncio.run(b.get_current_emotion(None))
    assert pooled["available"] and pooled["source"] == "server_multimodal"
    assert pooled["modalities"] == ["face", "voice"] and pooled["fused"]["used"] == {"face": 0.625, "voice": 0.375}
    assert pooled["fused"]["top"] == "sad" and pooled["fused"]["confidence"] > 0.5      # weak face + voice agree
    assert pooled["voice"] == {"top": "sad", "confidence": 0.6, "probs": SAD_VOICE["probs"], "seconds": 2.0,
                               "snr_db": 25.0}
    assert pooled["ser"] == {"status": "robot_unavailable"}

    context.update(voice_age=40.0)                                  # an old reading: the face alone again
    alone = asyncio.run(b.get_current_emotion(None))
    assert alone["modalities"] == ["face"] and alone["fused"]["top"] == "neutral" and alone["voice"] is None
    assert alone["fused"]["confidence"] is None and alone["fused"]["probabilities"] is None   # nothing clear

    context.update(words="happy", words_age=5.0)                    # what they just said decides
    said = asyncio.run(b.get_current_emotion(None))
    assert said["modalities"] == ["words"] and said["fused"]["top"] == "happy" and said["words"] == "happy"

    camera.emotion_samples = []
    context.update(words=None, voice_age=3.0)
    voice_only = asyncio.run(b.get_current_emotion(None))        # no face lately: the voice alone
    assert voice_only["available"] is False and voice_only["fused"] is None   # never a fused reading alone
    assert voice_only["modalities"] == [] and voice_only["source"] is None
    assert voice_only["voice"]["top"] == "sad"                       # the reading itself is still given

    b.mood_context = lambda: (_ for _ in ()).throw(RuntimeError("relay gone"))
    assert asyncio.run(b.get_current_emotion(None))["available"] is False   # a failing relay never fails the tool


PLAIN = {"neutral": 0.85, "happy": 0.05, "sad": 0.04, "fear": 0.02, "angry": 0.02, "surprise": 0.01, "disgust": 0.01}


def test_the_fused_block_never_contradicts_itself(camera):
    """Review of 16 Nov 2026: a neutral verdict came with its confidence taken from P(neutral) beside probabilities
    that showed sad. A plain face of 3 samples beside a voice read sad at 0.93 pools to sad 0.71, which the face
    contradicts (affect.fuse): the block says neutral with no confidence and no probabilities, never sad."""
    camera.emotion_samples = [(45.0 + i, PLAIN, False, "server") for i in range(3)]
    b, _ = backend(monotonic=lambda: 50.0)
    loud_sad = {**SAD_VOICE, "probs": {**SAD_VOICE["probs"], "sad": 0.93, "neutral": 0.07}, "confidence": 0.93}
    b.mood_context = lambda: {"voice": loud_sad, "voice_age": 2.0, "words": None, "words_age": None}
    answer = asyncio.run(b.get_current_emotion(None))
    assert answer["available"] and answer["modalities"] == ["face", "voice"]
    fused = answer["fused"]
    assert (fused["top"], fused["confidence"], fused["probabilities"]) == ("neutral", None, None)
    assert fused["used"] == {"face": 0.333, "voice": 0.667}          # what was pooled is still said
    plain = asyncio.run(backend(monotonic=lambda: 50.0)[0].get_current_emotion(None))   # the plain face alone
    assert plain["fused"]["top"] == "neutral" and plain["fused"]["confidence"] is None
    camera.emotion_samples = [(45.0 + i, WEAK_SAD, False, "server") for i in range(10)]
    agreed = asyncio.run(b.get_current_emotion(None))                 # a clear verdict keeps its numbers
    top = agreed["fused"]["top"]
    assert top == "sad" and agreed["fused"]["confidence"] == agreed["fused"]["probabilities"][top]
    assert max(agreed["fused"]["probabilities"], key=agreed["fused"]["probabilities"].get) == top


def test_family_mood_lines_from_gpt_live_keep_the_reliable_face_rule(camera):
    """Review of 16 Nov 2026: GPT-Live's dose events to family (a label check, a watch, a record's request, a refusal,
    a chat ended mid-watch) carried a bare {top, confidence} of the latest single frame, which dose_report.emotion_note
    took as it was. They now carry the face as a robot dose's is read (dose_emotion.face_reading over the last
    EMOTION_RECENT_SECONDS), so its rule applies: at least 4 uncovered faces, a clear top, the mouth mostly
    uncovered."""
    from app.services import dose_report

    sad = {"sad": 0.6, "neutral": 0.4}
    camera.emotion = {"detected": True, "emotion_type": "Sad", "emotion_score": 0.6, "probabilities": sad,
                      "error": None, "source": "server"}                 # the latest frame: sad
    camera.emotion_samples = [(48.0, sad, False, "server"), (49.0, sad, False, "server")]   # 2 faces in 30 s
    b, _ = backend(monotonic=lambda: 50.0)
    few = b._emotion_now()
    assert (few["top"], few["basis_samples"], few["uncertain"]) == ("sad", 2, True)
    assert dose_report.emotion_note(dose_report.family_face({"emotion": few})) is None   # no line on 2 faces
    camera.emotion_samples += [(44.0 + i, sad, False, "server") for i in range(4)]
    enough = b._emotion_now()
    assert (enough["basis_samples"], enough["uncertain"], enough["mostly_occluded"]) == (6, False, False)
    assert dose_report.emotion_note(enough)[0] == "😟 情緒：鏡頭判斷當時看起來難過（可能性 60%），請多關心"
    camera.emotion_samples = [(44.0 + i, sad, True, "server") for i in range(6)]   # the hand over the mouth
    covered = b._emotion_now()
    assert covered["mostly_occluded"] is True and dose_report.emotion_note(covered) is None
    camera.emotion_samples = [(10.0 + i, sad, False, "server") for i in range(6)]  # all older than 30 s
    assert b._emotion_now() is None


def test_the_robots_report_still_wins_when_it_has_one(camera):
    camera.emotion_samples = [(40.0 + i, WEAK_SAD, False, "server") for i in range(10)]
    b, _ = backend(monotonic=lambda: 50.0)
    b.mood_context = lambda: {"voice": SAD_VOICE, "voice_age": 3.0, "words": "happy", "words_age": 1.0}
    answer = asyncio.run(b.get_current_emotion(ROBOT_REPORT))
    assert answer["source"] == "robot_multimodal" and answer["fused"] == ROBOT_REPORT["fused"]
    assert answer["voice"] is None and answer["words"] is None


# ── memory, family, emergency ──

def test_remember_refuses_care_notes_and_needs_memory_consent(consent_on, monkeypatch):
    b, _ = backend()
    assert asyncio.run(b.remember("血壓藥吃完了", "care_note")) == {"stored": False,
                                                                "reason": "category_not_stored"}

    async def get_state(u_id):
        return {}
    monkeypatch.setattr(tool_registry.consent_service, "get_state", get_state)
    monkeypatch.setattr(memory, "consent_current", lambda state: False)
    assert asyncio.run(b.remember("喜歡喝茶", "preference")) == {"stored": False, "reason": "memory_off",
        "tell_patient": memory.OFF_TELL_PATIENT["zh-TW"]}


def test_remember_stores_a_valid_fact_from_the_chat(consent_on, monkeypatch):
    stored = []

    async def store_facts(conn, u_id, conversation_id, facts):
        stored.append((u_id, conversation_id, facts))
        return 1
    monkeypatch.setattr(memory, "store_facts", store_facts)
    monkeypatch.setattr(memory, "validate_fact",
                        lambda raw, *, today, source: {"kind": raw["kind"], "subject": "茶", "text": raw["text"],
                                                       "event_date": None} if source == "chat" else None)
    b, _ = backend()
    assert asyncio.run(b.remember("喜歡喝茶", "preference")) == {"stored": True, "kind": "like", "subject": "茶",
                                                                "reason": None}
    assert stored == [(7, "c-1", [{"kind": "like", "subject": "茶", "text": "喜歡喝茶", "event_date": None}])]
    monkeypatch.setattr(memory, "validate_fact", lambda raw, *, today, source: None)
    assert asyncio.run(b.remember("x", "routine")) == {"stored": False, "reason": "invalid_fact"}


def test_get_patient_memory_uses_the_same_dated_recall(consent_on, monkeypatch):
    from app.services import memory_graph
    calls = []
    notes = [{"subject": "grandson", "text": "Grandson visits", "said_on": "11/2"}]

    async def recall(conn, u_id, query, *, limit):
        calls.append((u_id, query, limit))
        return notes

    monkeypatch.setattr(memory_graph, "recall", recall)
    b, _ = backend()
    assert asyncio.run(b.get_patient_memory("grandson")) == asyncio.run(b.recall_memory("grandson")) == {
        "available": True, "notes": notes}
    assert calls == [(7, "grandson", 5), (7, "grandson", 5)]


def test_notify_family_goes_through_the_outbox_to_the_databases_contacts(monkeypatch):
    queued = []

    async def enqueue_to_contacts(conn, u_id, *, kind, priority, messages, dedupe_prefix, contact_flag):
        queued.append((u_id, kind, priority, messages, contact_flag))
        return 2
    monkeypatch.setattr(outbox, "enqueue_to_contacts", enqueue_to_contacts)

    async def run():
        registry = ToolRegistry(Robot(), backend()[0])
        new = await registry.execute("notify_family", {"reason": "mood", "severity": "high",
                                                       "message": "阿嬤今天心情低落", "urgency": None})
        old = await registry.execute("notify_family", {"message": "阿嬤今天心情不錯", "urgency": "low"})
        return new["result"], old["result"]

    new, old = asyncio.run(run())
    assert new == {"queued": True, "contacts": 2, "severity": "high", "urgency": "high", "reason": "mood",
                   "recipients": "verified_family_contacts", "failure": None}
    assert old["severity"] == "low" and old["reason"] is None
    assert queued == [(7, "live_agent_note", 0, [{"type": "text", "text": "🤖 小慈（mood）：阿嬤今天心情低落"}], None),
                      (7, "live_agent_note", 1, [{"type": "text", "text": "🤖 小慈：阿嬤今天心情不錯"}], None)]


def test_emergency_alert_raises_the_safety_alert_and_the_attention_gesture(monkeypatch):
    alerts = []

    async def alert_family(conn, u_id, conversation_id, text, dedupe):
        alerts.append((u_id, conversation_id, text, dedupe))
        return len(alerts) == 1
    monkeypatch.setattr(conversation, "alert_family", alert_family)

    async def run():
        robot = Robot()
        registry = ToolRegistry(robot, backend()[0])
        first = await registry.execute("emergency_alert", {"severity": "critical", "reason": "跌倒了"})
        second = await registry.execute("emergency_alert", {"severity": "high", "reason": "又跌倒"})
        return robot, first, second

    robot, first, second = asyncio.run(run())
    assert robot.emotes == ["alert_attention", "alert_attention"]
    assert first["result"]["alert"] == {"accepted": True, "severity": "critical", "alerted": True, "reason": None}
    assert first["result"]["gesture"]["status"] == "queued"
    assert second["result"]["alert"]["alerted"] is False
    assert alerts[0][:2] == (7, "c-1") and "跌倒了" in alerts[0][2] and "阿嬤" in alerts[0][2]
    assert alerts[0][3].startswith("tool:")


# ── the review's fixes ──

def test_the_watch_sees_a_new_event_even_when_the_sessions_list_is_at_its_cap(now, camera, monkeypatch):
    """monitor_service trims extra_events to EXTRA_EVENT_CAP from the front: events are known by id, not position."""
    camera.extra_events = [{"event_id": f"old-{i}", "decision": "uncertain", "confidence": 0.3} for i in range(20)]
    b, _ = backend(monotonic=lambda: 100.0)
    started = asyncio.run(b.start_pill_intake_detection(30, "Allegra"))
    assert asyncio.run(b.get_pill_intake_result(started["session_id"]))["result"] == "still_monitoring"
    camera.extra_events.append({"event_id": "new-1", "decision": "confirmed", "confidence": 0.86})
    del camera.extra_events[:-20]   # as monitor_service does
    assert len(camera.extra_events) == 20
    taken = asyncio.run(b.get_pill_intake_result(started["session_id"]))
    assert taken["result"] == "taken" and taken["confidence"] == 0.86

    asked = []

    async def create(conn, *, u_id, task_id, intk_ids, source, evidence, started_at=None):
        asked.append((intk_ids, source, started_at))
        return "req-9"
    monkeypatch.setattr(dose_confirmation, "create", create)
    answer = asyncio.run(b.record_medication_taken(medication_name="Allegra", session_id=started["session_id"]))
    assert answer["status"] == "pending_confirmation" and asked == [([2], "degraded", at(20, 15))]
    # the watch is spent: a second record needs the patient's word, and its started_at is no longer the watch's
    with pytest.raises(ToolError, match="unknown_session"):
        asyncio.run(b.record_medication_taken(medication_name="Allegra", session_id=started["session_id"]))


def test_a_stale_watch_never_authorises_a_record_without_its_session_id(now, camera, monkeypatch):
    asked = []

    async def create(conn, *, u_id, task_id, intk_ids, source, evidence, started_at=None):
        asked.append((source, started_at, evidence["session_id"], evidence["detector_result"]))
        return "req-3"
    monkeypatch.setattr(dose_confirmation, "create", create)
    b, _ = backend(monotonic=lambda: 100.0)
    asyncio.run(b.start_pill_intake_detection(30, "Allegra"))
    camera.extra_events.append({"event_id": "e1", "decision": "confirmed", "confidence": 0.9})
    with pytest.raises(ToolError, match="dose_not_confirmed"):
        asyncio.run(b.record_medication_taken("dose-2", False))         # no session named: the watch does not count
    answer = asyncio.run(b.record_medication_taken("dose-2", True))     # the patient's word, judged now
    assert answer["source"] == "patient_claim" and asked == [("patient_claim", None, None, None)]
    with pytest.raises(ToolError, match="unknown_session"):
        asyncio.run(b.record_medication_taken("dose-2", False, session_id="nope"))
    # with the patient's word an unknown watch is no detector evidence, never an error (tests/test_record_taken.py)
    again = asyncio.run(b.record_medication_taken("dose-2", True, session_id="nope"))
    assert again["source"] == "patient_claim" and asked[1] == ("patient_claim", None, None, None)


def test_family_notes_are_capped_and_never_repeated_in_a_conversation(monkeypatch):
    queued = []

    async def enqueue_to_contacts(conn, u_id, *, kind, priority, messages, dedupe_prefix, contact_flag):
        queued.append(dedupe_prefix)
        return 1
    monkeypatch.setattr(outbox, "enqueue_to_contacts", enqueue_to_contacts)
    b, _ = backend()
    first = asyncio.run(b.notify_family("今天心情不錯", "normal"))
    again = asyncio.run(b.notify_family("今天心情不錯", "high"))
    assert first["queued"] and again == {**again, "queued": False, "failure": "already_sent_this_conversation"}
    asyncio.run(b.notify_family("第二則", "normal"))
    asyncio.run(b.notify_family("第三則", "normal"))
    fourth = asyncio.run(b.notify_family("第四則", "emergency"))
    assert fourth["queued"] is False and fourth["failure"] == "limit_reached_this_conversation"
    assert queued == ["live_agent_note:c-1:0", "live_agent_note:c-1:1", "live_agent_note:c-1:2"]


def test_the_servers_face_result_is_read_from_the_emotion_report(camera):
    """MonitorSession.emotion is the EmotionService report, with the label map under "probabilities"."""
    camera.emotion = {"detected": True, "emotion_type": "Sad", "emotion_score": 0.7,
                      "probabilities": {"sad": 0.7, "happy": 0.3}, "error": None, "source": "server"}
    b, _ = backend(monotonic=lambda: 50.0)
    answer = asyncio.run(b.get_current_emotion(None))
    assert answer["available"] and answer["fused"]["top"] == "sad" and answer["fer"]["server"]["basis"] == "latest_frame"


class VisionOCR(FakeOCR):
    """An OCR service with the Gemini call describe_view uses (OCRService._call_gemini)."""

    def __init__(self, answer):
        super().__init__(answer)
        self.prompts = []

    def _call_gemini(self, prompt, img):
        self.prompts.append((prompt, img.shape))
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


def _jpeg():
    import cv2
    import numpy as np
    ok, buf = cv2.imencode(".jpg", np.full((48, 64, 3), 120, np.uint8))
    assert ok
    return buf.tobytes()


def test_describe_view_answers_from_the_vision_model(now):
    ocr = VisionOCR({"description": "一位穿藍色上衣的人坐在桌前。", "answer": "藍色", "people_visible": 1})
    b, _ = backend(ocr=ocr)

    class Robot2(Robot):
        async def capture_jpeg(self):
            self.frames += 1
            return _jpeg(), {"width": 64, "height": 48, "captured_at": 1.0}

    async def run():
        return await ToolRegistry(Robot2(), b, clock=lambda: 100.0).execute("describe_view",
                                                                            {"question": "我穿什麼顏色的衣服？"})
    answer = asyncio.run(run())["result"]
    assert answer == {"available": True, "question": "我穿什麼顏色的衣服？", "description": "一位穿藍色上衣的人坐在桌前。",
                      "answer": "藍色", "people_visible": 1, "frame_id": answer["frame_id"]}
    assert "我穿什麼顏色的衣服？" in ocr.prompts[0][0] and ocr.prompts[0][1] == (48, 64, 3)


def test_describe_view_and_the_label_readers_refuse_when_cloud_vision_is_off(now, monkeypatch):
    monkeypatch.setattr(tool_registry.config, "LIVE_VISION_CLOUD", False)
    ocr = VisionOCR({"description": "x", "answer": "y", "people_visible": 0})
    b, _ = backend(ocr=ocr)
    assert asyncio.run(b.describe_view(b"jpeg", "誰在這裡？")) == {"available": False, "reason": "vision_off",
                                                               "description": None, "answer": None}
    assert asyncio.run(b.verify_medication(b"jpeg", "Allegra"))["reason"] == "vision_off"
    assert asyncio.run(b.identify_medicine(b"jpeg", None))["reason"] == "vision_off"
    assert ocr.prompts == [] and ocr.images == []


class FrameRobot(Robot):
    """A robot whose frames are real JPEGs, so the vision model's call can decode them."""

    async def capture_jpeg(self):
        self.frames += 1
        return _jpeg(), {"width": 64, "height": 48, "captured_at": 1.0}


def test_describe_view_is_one_step_it_takes_its_own_frame(now):
    # 16 Nov 2026 22:54: 「你看我穿什麼衣服」 made the backend call camera (203 ms), then describe_view about 2 s later.
    # describe_view alone takes the frame itself, through camera() as the camera tool does
    ocr = VisionOCR({"description": "一位穿紅色外套的人。", "answer": "紅色外套", "people_visible": 1})
    b, _ = backend(ocr=ocr)
    robot, clock = FrameRobot(), [100.0]

    async def run():
        registry = ToolRegistry(robot, b, clock=lambda: clock[0])
        first = await registry.execute("describe_view", {"question": "你看我穿什麼衣服"})
        clock[0] += tool_registry.FRAME_FRESHNESS_SECONDS + 0.1
        second = await registry.execute("describe_view", {"question": "那現在呢"})
        shot = await registry.execute("camera", {})
        third = await registry.execute("describe_view", {"question": "你看這個"})
        return first, second, shot, third

    first, second, shot, third = asyncio.run(run())
    assert first["ok"] and first["result"]["available"] and first["result"]["answer"] == "紅色外套"
    assert first["result"]["frame_id"]
    assert second["result"]["frame_id"] != first["result"]["frame_id"]   # a stale frame is taken again
    assert third["result"]["frame_id"] == shot["result"]["frame_id"]     # a fresh camera frame is used as it is
    assert robot.frames == 3 and [prompt[1] for prompt in ocr.prompts] == [(48, 64, 3)] * 3


def test_describe_view_refuses_as_the_camera_does(now, monkeypatch):
    """The look's frame comes the camera tool's way, over the chat's robot link (agent_bridge.RelayRobotLink), whose
    chat the relay's consent checks hold: what stops the camera stops the look with the same error, before any vision
    call; and with the cloud vision off the frame never reaches the vision model."""
    from app.services.agent_bridge import RelayRobotLink
    ocr = VisionOCR({"description": "x", "answer": "y", "people_visible": 0})

    async def refused():
        """The robot answers the frame request with its error (no camera)."""
        async def send(message):
            link.answer({"type": "frame", "request_id": message["request_id"], "error": "no_camera"})
        link = RelayRobotLink(send)
        registry = ToolRegistry(link, backend(ocr=ocr)[0], clock=lambda: 100.0)
        return (await registry.execute("camera", {}),
                await registry.execute("describe_view", {"question": "你看我穿什麼衣服"}))

    async def withdrawn():
        """The chat ends while the frame request waits (robot or check-in consent withdrawn, access_withdrawn): the
        relay closes the link (live_session: tools.robot.close())."""
        sent = []

        async def send(message):
            sent.append(message["type"])
        link = RelayRobotLink(send)
        registry = ToolRegistry(link, backend(ocr=ocr)[0], clock=lambda: 100.0)
        answers = []
        for name, args in (("camera", {}), ("describe_view", {"question": "你看這個"})):
            call = asyncio.ensure_future(registry.execute(name, args))
            while len(sent) < len(answers) + 1:
                await asyncio.sleep(0)
            link.close()
            answers.append(await call)
        return sent, answers

    camera, look = asyncio.run(refused())
    assert camera == {"ok": False, "tool": "camera", "error": "camera_failed: no_camera"}
    assert look == {"ok": False, "tool": "describe_view", "error": "camera_failed: no_camera"}
    sent, (camera, look) = asyncio.run(withdrawn())
    assert sent == ["camera", "camera"]   # the look asked the robot for its frame exactly as the camera tool does
    assert camera == {"ok": False, "tool": "camera", "error": "robot_gone"}
    assert look == {"ok": False, "tool": "describe_view", "error": "robot_gone"}
    assert ocr.prompts == []

    monkeypatch.setattr(tool_registry.config, "LIVE_VISION_CLOUD", False)

    async def vision_off():
        return await ToolRegistry(FrameRobot(), backend(ocr=ocr)[0], clock=lambda: 100.0).execute(
            "describe_view", {"question": "你看到什麼"})
    answer = asyncio.run(vision_off())
    assert answer["ok"] and answer["result"]["available"] is False and answer["result"]["reason"] == "vision_off"
    assert answer["result"]["description"] is None and answer["result"]["answer"] is None
    assert ocr.prompts == [] and ocr.images == []


def test_the_instructions_send_a_look_straight_to_describe_view():
    # The backend asked for camera first because its instructions said so ("camera() first", and the camera tool's
    # "Use it before any visual question"); a look is now one describe_view call
    text = gpt_live_config.BACKEND_INSTRUCTION
    words = " ".join(text.split())
    assert "camera() first, then" not in words and "Use it before any visual question" not in words
    sees = words[words.index("WHAT REACHY SEES"):words.index("MEDICATION DUE")]
    for question in ('"what do you see"', '"what am I wearing"', '"look at this"', '"Can you see me?"'):
        assert question in sees
    assert "describe_view takes its own fresh camera frame, so call it directly, never camera() first" in sees
    assert "use it only when the patient asks whether Reachy's camera works" in sees
    identify = words[words.index("MEDICINE IDENTIFICATION"):words.index("WHAT REACHY SEES")]
    assert "no camera() call before it" in identify
    tools = {tool["name"]: tool["description"] for tool in gpt_live_config.TOOLS_SCHEMA}
    assert "never call this before them" in tools["camera"] and "before any visual question" not in tools["camera"]
    assert "Take a fresh camera frame itself" in tools["describe_view"]
    assert "no camera call before it" in tools["describe_view"] and "look at this" in tools["describe_view"]
    assert "no camera call first" in tools["identify_medicine"]
    zh, en = gpt_live_config.live_tool_note("zh-TW"), gpt_live_config.live_tool_note("en")
    assert "你看這個" in zh and "看一次就好" in zh and "不要叫後端先拍照" in zh and "用相機看" not in zh
    assert "one look, which takes its own photo" in en and '"look at this"' in en and "goes to the camera" not in en


def test_a_medicine_in_view_is_identify_medicines_never_named_by_a_look():
    # Review of 17 Nov 2026: GPT-Live's note named describe_view for "look at this" and "what are they holding", so
    # its request could send a held medicine box to the look (no match against the patient's medicines, no
    # prescription caveat). The note names no tool and sends "which medicine is this?" to the backend's medicine identification,
    # and the backend's instructions keep that with identify_medicine whatever the request says
    zh, en = gpt_live_config.live_tool_note("zh-TW"), gpt_live_config.live_tool_note("en")
    assert "describe_view" not in zh and "describe_view" not in en
    assert "「你看這是什麼藥」" in zh and "交給後端認藥" in zh
    assert '"what medicine is this?"' in en and "goes to the backend to identify the medicine" in en
    words = " ".join(gpt_live_config.BACKEND_INSTRUCTION.split())
    sees = words[words.index("WHAT REACHY SEES"):words.index("MEDICATION DUE")]
    assert ("Whatever the Live model's request says, a question about which medicine is in view" in sees
            and "goes to identify_medicine (MEDICINE IDENTIFICATION), never to describe_view" in sees)
    tools = {tool["name"]: tool["description"] for tool in gpt_live_config.TOOLS_SCHEMA}
    assert "use identify_medicine or verify_medication" in tools["describe_view"]


def test_the_looks_answer_reads_out_no_names_or_labels_either(now):
    # Review of 17 Nov 2026: the vision prompt kept names and identity guesses out of "description" only, while
    # "answer" (spoken, and sent on to the backend) could read a held pharmacy bag's 「王小明的藥袋，台大醫院」.
    # Both keys now follow the label readers' limit (_read_labels keeps medicine names only; the look not even those)
    ocr = VisionOCR({"description": "一個人拿著一個藥袋。", "answer": "一個藥袋", "people_visible": 1})
    b, _ = backend(ocr=ocr)
    answer = asyncio.run(b.describe_view(_jpeg(), "你看這個"))
    assert answer["available"] and answer["answer"] == "一個藥袋"
    prompt = ocr.prompts[0][0]
    rules = prompt[prompt.index("In both"):prompt.index("The question:")]
    assert 'In both "description" and "answer": no names, no guesses about identity, age or health' in rules
    for item in ("a person's name", "an ID number", "an address", "a phone number", "a hospital, clinic or pharmacy",
                 "a diagnosis", "a medicine name printed or written in view", "「一個藥袋」", "「一盒藥」"):
        assert item in rules
    assert prompt.endswith("The question: 你看這個")


# ── the time, web search and reminders (14 Oct 2026) ──

def test_get_current_time_reads_the_clock_at_the_call_here_or_in_a_place(monkeypatch):
    registry = ToolRegistry(Robot(), backend()[0])
    home = asyncio.run(registry.execute("get_current_time", {"place": None}))
    assert home["ok"] and home["result"]["status"] == "home" and home["result"]["timezone"] == "Asia/Taipei"
    assert home["result"]["spoken"] and home["result"]["weekday"].startswith("星期")
    tokyo = asyncio.run(registry.execute("get_current_time", {"place": "東京現在幾點"}))
    assert tokyo["result"]["status"] == "ok" and tokyo["result"]["hours_from_home"] == 1.0
    assert asyncio.run(registry.execute("get_current_time", {"place": "火星"}))["result"]["status"] == "not_found"


def test_search_web_runs_the_search_with_the_live_connections_key(monkeypatch):
    from app.services import ai_settings, web_search
    calls = []
    monkeypatch.setattr(ai_settings, "live_target", lambda snapshot=None: ai_settings.LiveTarget("sk-live", "gpt-live-1", "marin"))
    monkeypatch.setattr(web_search, "search", lambda query, language, api_key: calls.append((query, language, api_key)) or {
        "status": "ok", "query": query, "answer": "找到了。", "sources": [{"title": str(i), "url": f"u{i}"} for i in range(6)],
        "queries": [query], "searched": True})
    registry = ToolRegistry(Robot(), backend()[0])
    answer = asyncio.run(registry.execute("search_web", {"query": " Reachy Mini 最新消息 ", "max_results": 2}))
    assert calls == [("Reachy Mini 最新消息", "zh-TW", "sk-live")]
    assert answer["ok"] and answer["result"]["answer"] == "找到了。" and len(answer["result"]["sources"]) == 2
    assert asyncio.run(registry.execute("search_web", {"query": "", "max_results": None})) == {
        "ok": False, "tool": "search_web", "error": "query_required"}
    monkeypatch.setattr(ai_settings, "live_target", lambda snapshot=None: None)
    off = asyncio.run(registry.execute("search_web", {"query": "x", "max_results": None}))
    assert off["ok"] and off["result"] == {"status": "unavailable", "query": "x", "reason": "no_live_connection"}


def test_set_and_cancel_reminder_go_to_the_reminder_service_with_the_patient_and_language(monkeypatch):
    from app.services import reminders
    created, cancelled = [], []

    async def create(u_id, **kw):
        created.append((u_id, kw))
        return {"status": "scheduled", "reminder_id": "r-1", "text": "時間到了，請吃第一種藥，Adapalene。"}

    async def cancel(u_id, reminder_id=None):
        cancelled.append((u_id, reminder_id))
        return {"status": "cancelled", "count": 1}

    monkeypatch.setattr(reminders, "create", create)
    monkeypatch.setattr(reminders, "cancel", cancel)
    registry = ToolRegistry(Robot(), backend()[0])
    answer = asyncio.run(registry.execute("set_reminder", {"what": None, "medication_name": None, "position": 1,
                                                           "in_minutes": 1, "at_time": None, "day": None}))
    assert answer["ok"] and answer["result"]["text"] == "時間到了，請吃第一種藥，Adapalene。"
    assert created == [(7, {"what": None, "medication_name": None, "position": 1, "in_minutes": 1, "at_time": None,
                            "day": None, "language": "zh-TW", "conversation_id": "c-1"})]
    assert asyncio.run(registry.execute("cancel_reminder", {"reminder_id": None}))["result"]["count"] == 1
    assert cancelled == [(7, None)]


# ── dances and stops (agent tool fixes, Task 5: on 16 Oct 2026 Reachy did not stop) ──

class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def test_a_dance_without_repeat_plays_two_moves_so_there_is_time_to_stop_it():
    robot = Robot()
    answer = asyncio.run(ToolRegistry(robot, backend()[0]).execute("dance", {"dance": None, "repeat": None}))
    assert gpt_live_config.DEFAULT_DANCE_REPEAT == 2
    assert answer["ok"] and answer["result"]["repeat"] == 2 and robot.emotes == ["dance:None:2"]
    (schema,) = [tool for tool in gpt_live_config.TOOLS_SCHEMA if tool["name"] == "dance"]
    assert "null: 2" in schema["parameters"]["properties"]["repeat"]["description"]
    assert "null means 2" in gpt_live_config.BACKEND_INSTRUCTION
    assert "stopped_by_patient" in schema["description"] and "stopped_by_patient" in gpt_live_config.BACKEND_INSTRUCTION


def test_a_dance_right_after_a_stop_is_refused_until_the_hold_ends_or_the_patient_asks_again():
    async def run():
        clock, robot = Clock(), Robot()
        r = ToolRegistry(robot, backend()[0], clock=clock)
        await r.execute("dance", {"dance": "simple_nod", "repeat": None})
        await r.execute("stop_dance", {})
        clock.now += tool_registry.STOP_HOLD_SECONDS - 0.1
        held = await r.execute("dance", {"dance": None, "repeat": None})
        unknown = await r.execute("dance", {"dance": "moonwalk", "repeat": None})   # still checked first
        clock.now += 0.2
        after_hold = await r.execute("dance", {"dance": None, "repeat": None})
        await r.execute("stop_dance", {})
        held_again = await r.execute("dance", {"dance": None, "repeat": None})
        r.dance_asked()                                    # the patient asks to dance again
        asked = await r.execute("dance", {"dance": "yeah_nod", "repeat": 1})
        return robot, held, unknown, after_hold, held_again, asked

    robot, held, unknown, after_hold, held_again, asked = asyncio.run(run())
    assert held == held_again == {"ok": False, "tool": "dance", "error": "stopped_by_patient"}
    assert unknown["error"] == "unknown_dance"
    assert after_hold["ok"] and asked["ok"]
    assert robot.emotes == ["dance:simple_nod:2", "stop_dance", "dance:None:2", "stop_dance", "dance:yeah_nod:1"]


def test_a_stop_ends_the_backstops_shared_dance_so_gpt_lives_late_call_is_held():
    async def run():
        robot = Robot()
        r = ToolRegistry(robot, backend()[0], clock=Clock())
        await r.run_intent("dance", {"dance": None, "repeat": None})   # the relay's backstop danced
        await r.execute("stop_dance", {})                               # GPT-Live's stop, same turn
        late = await r.execute("dance", {"dance": None, "repeat": None})   # its dance call for the first words
        return robot, late

    robot, late = asyncio.run(run())
    assert late == {"ok": False, "tool": "dance", "error": "stopped_by_patient"}
    assert robot.emotes == ["dance:None:2", "stop_dance"]


@pytest.mark.parametrize("delay", [0, tool_registry.INTENT_SHARE_SECONDS + 1,
                                   tool_registry.STOP_HOLD_SECONDS + 1])
def test_the_relays_stop_is_shared_across_the_patients_next_turn_until_a_dance_starts(delay):
    async def run():
        clock, robot = Clock(), Robot()
        r = ToolRegistry(robot, backend()[0], clock=clock)
        await r.execute("dance", {"dance": None, "repeat": None})
        await r.run_intent("stop_dance", {})               # the relay's stop, at the patient's word
        r.forget_intents()                                 # the patient's next turn
        clock.now += delay                                # GPT-Live may delegate well after its usual grace
        shared = await r.execute("stop_dance", {})         # GPT-Live's stop for the first words
        r.dance_asked()
        await r.execute("dance", {"dance": None, "repeat": None})   # a new dance
        fresh = await r.execute("stop_dance", {})          # a stop for it stops it
        return robot, shared, fresh

    robot, shared, fresh = asyncio.run(run())
    assert shared["ok"] and fresh["ok"]
    assert robot.emotes == ["dance:None:2", "stop_dance", "dance:None:2", "stop_dance"]


def test_a_failed_backstop_stop_can_be_retried_after_its_share_window():
    async def run():
        clock, robot = Clock(), Robot()
        registry = ToolRegistry(robot, backend()[0], clock=clock)
        calls = []

        async def stop():
            calls.append(1)
            if len(calls) == 1:
                raise ToolError("stop_dance_failed")
            return {"status": "cancelled"}

        registry._handlers["stop_dance"] = stop
        failed = await registry.run_intent("stop_dance", {})
        assert not failed["ok"]
        clock.now += tool_registry.INTENT_SHARE_SECONDS + 1
        retried = await registry.execute("stop_dance", {})
        assert retried["ok"] and len(calls) == 2

    asyncio.run(run())


class LoadingRobot(Robot):
    """The real robot (medcare-reachy-bridge reachy_hardware.start_move): a dance call loads the move off the event
    loop (from disk on the first dance), then starts it and answers. A stop that comes while it loads finds no move,
    answers idle, and the move starts after it."""

    def __init__(self):
        super().__init__()
        self.loaded, self.running = asyncio.Event(), None

    async def dance(self, name, repeat):
        await self.loaded.wait()
        self.running = name or "side_to_side_sway"
        return await super().dance(name, repeat)

    async def stop_dance(self):
        self.emotes.append("stop_dance")
        stopped, self.running = self.running, None
        return {"status": "cancelled", "dance": stopped} if stopped else {"status": "idle"}


async def _settle():
    for _ in range(10):
        await asyncio.sleep(0)


async def _dance_loading(registry):
    """GPT-Live's dance call, which the robot has not answered yet: it still loads the move."""
    asked = asyncio.ensure_future(registry.execute("dance", {"dance": None, "repeat": None}))
    await _settle()                                        # the call reaches the robot, which loads the move
    return asked


def test_a_stop_while_the_robot_still_loads_the_dance_stops_it_once_it_starts():
    # A stop said while the robot loads the move is a stop (dancing counts from the call). The robot answers it idle
    # and starts the move after it, so the stop goes to the robot again when the dance answers, and the stop's answer
    # says the dance was stopped (Task 5 fix round: the robot went on dancing and GPT-Live heard idle)
    async def run():
        robot = LoadingRobot()
        r = ToolRegistry(robot, backend()[0], clock=Clock())
        asked = await _dance_loading(r)
        waiting = r.dancing()
        stop = await r.execute("stop_dance", {})
        robot.loaded.set()                                 # the move starts after the stop
        dance = await asked
        await _settle()                                    # the second stop runs as a task of its own (round 3)
        return robot, waiting, stop, dance, r.dancing()

    robot, waiting, stop, dance, dancing = asyncio.run(run())
    assert waiting and not dancing
    assert robot.emotes == ["stop_dance", "dance:None:2", "stop_dance"] and robot.running is None
    assert dance == {"ok": False, "tool": "dance", "error": "stopped_by_patient"}
    assert stop["ok"] and stop["result"]["status"] == "cancelled"


def test_a_dance_asked_for_again_while_the_first_still_loads_is_not_stopped():
    # 「停」 then 「再跳一次」 before the robot answered the first dance: the patient wants a dance after all
    async def run():
        robot = LoadingRobot()
        r = ToolRegistry(robot, backend()[0], clock=Clock())
        asked = await _dance_loading(r)
        await r.execute("stop_dance", {})
        r.dance_asked()
        robot.loaded.set()
        return robot, await asked

    robot, dance = asyncio.run(run())
    assert dance["ok"] and dance["result"]["status"] == "started"
    assert robot.emotes == ["stop_dance", "dance:None:2"] and robot.running == "side_to_side_sway"


def test_a_stop_with_no_dance_waiting_for_its_answer_says_what_the_robot_said():
    async def run():
        robot = LoadingRobot()
        r = ToolRegistry(robot, backend()[0], clock=Clock())
        return await r.execute("stop_dance", {})

    assert asyncio.run(run())["result"] == {"status": "idle"}


# ── round 3 of 17 Oct 2026 (Task 5's review) ──

def test_a_dance_the_robot_refuses_is_no_dance_running():
    # Before, dancing() stayed true for 25 s, and a bare 「好了」 sent stop_dance to an idle robot and started the hold
    class Refusing(Robot):
        async def dance(self, name, repeat):
            raise ToolError("dance_failed: gestures off")

    async def run():
        r = ToolRegistry(Refusing(), backend()[0], clock=Clock())
        return await r.execute("dance", {"dance": None, "repeat": None}), r.dancing()

    answer, dancing = asyncio.run(run())
    assert answer == {"ok": False, "tool": "dance", "error": "dance_failed: gestures off"} and not dancing


def test_a_dance_that_fails_after_a_later_dance_was_called_leaves_that_one_running():
    class Replaced(Robot):
        def __init__(self):
            super().__init__()
            self.gate, self.calls = asyncio.Event(), 0

        async def dance(self, name, repeat):
            self.calls += 1
            if self.calls == 1:
                await self.gate.wait()
                raise ToolError("dance_failed: replaced")
            return await super().dance(name, repeat)

    async def run():
        clock, robot = Clock(), Replaced()
        r = ToolRegistry(robot, backend()[0], clock=clock)
        first = asyncio.ensure_future(r.execute("dance", {"dance": None, "repeat": None}))
        await _settle()
        clock.now += 1.0
        second = await r.execute("dance", {"dance": "simple_nod", "repeat": 1})
        robot.gate.set()
        return await first, second, r.dancing()

    first, second, dancing = asyncio.run(run())
    assert first["error"] == "dance_failed: replaced" and second["ok"] and dancing


class SecondStop(LoadingRobot):
    """A robot whose second stop (the one sent again once the dance answers) fails, or answers only after `late`."""

    def __init__(self, fail=False, late=0.0):
        super().__init__()
        self.fail, self.late, self.stops = fail, late, 0

    async def stop_dance(self):
        self.stops += 1
        if self.stops == 1:
            return await super().stop_dance()
        self.emotes.append("stop_dance")
        if self.fail:
            raise ToolError("stop_dance_failed: robot_did_not_answer")
        await asyncio.sleep(self.late)
        stopped, self.running = self.running, None
        return {"status": "cancelled", "dance": stopped}


async def _stop_while_loading(robot, load=True):
    r = ToolRegistry(robot, backend()[0], clock=Clock())
    asked = await _dance_loading(r)
    await r.execute("stop_dance", {})
    if load:
        robot.loaded.set()                                 # the move starts after the stop
    dance = await asked
    await _settle()
    return dance


@pytest.mark.parametrize("robot", [SecondStop(fail=True), SecondStop(late=0.5)], ids=["fails", "late"])
def test_the_second_stops_error_or_lateness_never_replaces_stopped_by_patient(monkeypatch, robot):
    # It runs as a task of its own: before, it ran inside the dance's own time limit, so a late or failed second stop
    # made the dance answer tool_timeout or stop_dance_failed, and the backstop said "I can't dance right now"
    monkeypatch.setitem(tool_registry.TIMEOUTS, "dance", 0.2)
    dance = asyncio.run(_stop_while_loading(robot))
    assert dance == {"ok": False, "tool": "dance", "error": "stopped_by_patient"}
    assert robot.emotes[:3] == ["stop_dance", "dance:None:2", "stop_dance"]


def test_a_dance_that_fails_after_a_stop_came_during_its_load_sends_the_stop_again():
    class FailingLoad(LoadingRobot):
        async def dance(self, name, repeat):
            await self.loaded.wait()
            raise ToolError("dance_failed: robot_did_not_answer")

    robot = FailingLoad()
    dance = asyncio.run(_stop_while_loading(robot))
    assert dance == {"ok": False, "tool": "dance", "error": "stopped_by_patient"}
    assert robot.emotes == ["stop_dance", "stop_dance"]


def test_a_dance_that_times_out_after_a_stop_came_during_its_load_sends_the_stop_again(monkeypatch):
    monkeypatch.setitem(tool_registry.TIMEOUTS, "dance", 0.05)
    robot = LoadingRobot()                                 # it never answers the dance
    dance = asyncio.run(_stop_while_loading(robot, load=False))
    assert dance == {"ok": False, "tool": "dance", "error": "stopped_by_patient"}
    assert robot.emotes == ["stop_dance", "stop_dance"]


def test_gpt_lives_dance_calls_answered_stopped_by_patient_are_counted():
    # GPT-Live says Reachy stopped when its dance is refused so (BACKEND_INSTRUCTION): the relay's stop line is then
    # not said as well. The backstop's own dances are not counted
    async def run():
        r = ToolRegistry(Robot(), backend()[0], clock=Clock())
        await r.execute("dance", {"dance": None, "repeat": None})
        await r.execute("stop_dance", {})
        before = r.stops_told
        await r.run_intent("dance", {"dance": None, "repeat": None})
        backstop = r.stops_told
        await r.execute("dance", {"dance": None, "repeat": None})
        return before, backstop, r.stops_told

    assert asyncio.run(run()) == (0, 0, 1)


@pytest.mark.parametrize("name, first, second, shared", [
    ("recall_memory", {"query": "卡拉OK比賽"}, {"query": "女兒"}, False),
    ("recall_memory", {"query": "卡拉OK 比賽"}, {"query": "  卡拉ok   比赛 \t"}, True),
    ("get_patient_memory", {"query": "女兒"}, {"query": "比賽"}, False),
    ("get_weather", {"location": "台北"}, {"location": "高雄"}, False),
    ("get_weather", {"location": "臺北"}, {"location": " 臺北 "}, True),
    ("search_web", {"query": "news", "max_results": 2}, {"query": "news", "max_results": 3}, False),
    ("search_web", {"query": "News", "max_results": None}, {"query": " news "}, True),
    ("camera", {"reason": "look at me"}, {"reason": "check the camera"}, True),
    ("describe_view", {"question": "look at me"}, {"question": "what am I wearing"}, True),
    ("identify_medicine", {"question": "read this label"}, {"question": "what medicine is this"}, True),
    ("verify_medication", {"question": "is this my medicine"}, {"question": "check the label"}, True),
    ("verify_prescription", {"question": "read this prescription"}, {"question": "check my prescription"}, True),
    ("notify_family", {"message": "請打電話給我"}, {"message": "請家人聯絡我"}, True),
    ("record_medication_taken", {"medication_id": "dose-12", "patient_confirmed": True},
     {"medication_id": " dose-12 ", "medication_name": "Allegra"}, True),
    ("record_medication_taken", {"medication_id": "dose-12"}, {"medication_id": "dose-13"}, False),
])
def test_intent_sharing_matches_data_arguments_but_preserves_actions_and_looks(name, first, second, shared):
    async def scenario():
        b, _ = backend()
        now, calls = [100.0], []
        registry = ToolRegistry(Robot(), b, clock=lambda: now[0])

        async def handler(**args):
            calls.append(args)
            return {"arguments": args}

        registry._handlers[name] = handler
        original = await registry.run_intent(name, first)
        now[0] += tool_registry.INTENT_SHARE_SECONDS / 2
        answer = await registry.execute(name, second)
        assert original["ok"] and answer["ok"]
        assert len(calls) == (1 if shared else 2)
        expected = first if shared else second
        assert answer["result"]["arguments"] == {key: value for key, value in expected.items() if value is not None}
        if shared:
            assert answer is original
        # Even an identical lookup/action is fresh outside the sharing window.
        now[0] += tool_registry.INTENT_SHARE_SECONDS
        await registry.execute(name, first)
        assert len(calls) == (2 if shared else 3)

    asyncio.run(scenario())


def test_intent_sharing_has_one_owner_and_classifies_every_tool():
    import ast
    from pathlib import Path

    by_arguments, by_name = tool_registry.SHARE_BY_ARGUMENTS, tool_registry.SHARE_BY_NAME
    assert not by_arguments & by_name
    assert by_arguments | by_name == {tool["name"] for tool in gpt_live_config.TOOLS_SCHEMA}
    root = Path(__file__).resolve().parents[1]
    tree = ast.parse((root / "app/services/tool_registry.py").read_text(encoding="utf-8-sig"))
    registry = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "ToolRegistry")
    readers = {node.name for node in registry.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
               for child in ast.walk(node) if isinstance(child, ast.Name)
               and child.id in {"SHARE_BY_ARGUMENTS", "SHARE_BY_NAME"}}
    assert readers == {"_shared_as"}
    for name in ("run_intent", "execute"):
        method = next(node for node in registry.body if getattr(node, "name", None) == name)
        assert sum(isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                   and node.func.attr == "_shared_as" for node in ast.walk(method)) == 1
    # Both the sharing deadline and the stop/dance invalidation stay in this
    # registry. A relay must not acquire its own stale-result policy.
    owners = {"run_intent", "execute", "forget_intents", "dance", "stop_dance"}
    for path in (root / "app").rglob("*.py"):
        source = ast.parse(path.read_text(encoding="utf-8-sig"))
        for method in ast.walk(source):
            if not isinstance(method, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if any(isinstance(node, ast.Attribute) and node.attr == "_intent_runs"
                   and isinstance(node.ctx, ast.Load) for node in ast.walk(method)):
                assert path == root / "app/services/tool_registry.py" and method.name in owners, \
                    f"second backstop-sharing owner: {path}:{method.lineno}"


@pytest.mark.parametrize("name", sorted(tool_registry.SHARE_BY_ARGUMENTS))
def test_every_argument_shared_key_includes_arguments(name):
    assert ToolRegistry._shared_as(name, {"query": "first"}) != ToolRegistry._shared_as(name, {"query": "second"})
    assert ToolRegistry._shared_as(name, {"value": 1}) != ToolRegistry._shared_as(name, {"value": True})
    assert ToolRegistry._shared_as(name, None) != ToolRegistry._shared_as(name, {})


@pytest.mark.parametrize("name", sorted(tool_registry.SHARE_BY_NAME - {"record_medication_taken"}))
def test_actions_and_camera_reads_still_share_by_name(name):
    assert ToolRegistry._shared_as(name, {"message": "first"}) == ToolRegistry._shared_as(name, {"message": "second"})
