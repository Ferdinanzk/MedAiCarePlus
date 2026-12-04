"""One robot/server acceptance test, six stories. Run scripts/whole-flow-test.sh.

The camera and audio are fake; authentication, routes, leases, dose decisions,
family answers and notification outbox writes use the two real applications.
"""

import asyncio
from collections import Counter
from datetime import datetime, timedelta, timezone
import io
import json
import os
from pathlib import Path
import socket
import time
from types import SimpleNamespace
from urllib.parse import unquote, urlparse
import uuid
import wave

import pytest

if os.getenv("RUN_DEMO_DB_TESTS") != "1":
    pytest.skip("whole flow needs an isolated PostgreSQL: RUN_DEMO_DB_TESTS=1", allow_module_level=True)

DB = urlparse(os.environ.get("DATABASE_URL", ""))
DB_NAME = unquote(DB.path.lstrip("/"))
if (DB.scheme not in ("postgres", "postgresql") or not DB.hostname
        or DB.hostname.lower().rstrip(".") == "postgres" or DB_NAME == "medcareai2"
        or not DB_NAME.startswith("medtest_")):
    pytest.skip("this test empties its database: run scripts/whole-flow-test.sh", allow_module_level=True)

# Live .env values (4 Dec); INTAKE_V1_COLLECT and TZ are from docker-compose.yml.
os.environ.update(REACHY_DEMO_MODE="1", LIVE_VOICE_TEST="1", LIVE_TOOLS="1", FAMILY_CALL="1",
                  FAMILY_CALL_AFTER_VISITS="3", INTAKE_V1_COLLECT="0", TZ="Asia/Taipei",
                  PUBLIC_BASE_URL="https://whole-flow.invalid", LINE_CHANNEL_ACCESS_TOKEN="",
                  LINE_CHANNEL_SECRET="", OPENAI_API_KEY="", OPENROUTER_API_KEY="", GEMINI_API_KEY="")

import asyncpg
import httpx
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from itsdangerous import URLSafeTimedSerializer
import requests

from app import config, database
from app.jobs import missed_dose_job
from app.routers import api_device, api_medications, api_reachy
from app.services import (ai_settings, consent_service, demo_medicine, dose_confirmation,
                          legal_service, med_clips, monitor_service, side_talk, voice_lines)
from app.services.device_auth import hash_token, issue_token
from app.services.face_recognition_service import FaceRecognitionService
from app.services.line_service import LineService
from app.services.schedule import DoseRefused
from medcare_reachy.bridge.app_client import AppClient
from medcare_reachy.bridge.lines import LINE_IDS
from medcare_reachy.bridge.session import SlotSession
from medcare_reachy.bridge.tests.fakes import (FakeClock, FakeClips, FakeLines, FakeRobot,
                                             FakeSpeaker, FakeStream, FakeVoice)


class WholeFlow:
    def __init__(self, monkeypatch, folder, *, wake=False, retries=3):
        self.patch, self.folder = monkeypatch, folder
        self.allow_wake, self.retries = wake, retries
        self.clock, self.robot, self.clips = FakeClock(), FakeRobot(), FakeClips()
        self.stream, self.lines = FakeStream(), FakeLines()
        self.voice = FakeVoice(self.clock)
        self.heard, self.http, self.states = [], [], []
        self.outside_calls, self.direct_line = [], []
        self.pool = self.client = self.browser = self.slot = None
        self.real_origin = time.monotonic()
        self.clock.monotonic = lambda: self.clock.t + time.monotonic() - self.real_origin
        self.last_heartbeat = self.clock.monotonic()
        self.patient_visible = False
        self.clock.wall = lambda: datetime.now(timezone.utc)

    async def __aenter__(self):
        self.before_tasks = asyncio.all_tasks()
        self.pool = await asyncpg.create_pool(os.environ["DATABASE_URL"], min_size=2, max_size=8,
                                             command_timeout=10)
        # Every imported-by-name get_pool still reads this same module global.
        self.patch.setattr(database, "_pool", self.pool)
        self.stub_hardware()
        self.server = FastAPI()
        for router in (api_device.router, api_reachy.router, api_medications.router):
            self.server.include_router(router)

        @self.server.exception_handler(DoseRefused)
        async def refused(request, error):
            return JSONResponse(error.body(), status_code=409)

        @self.server.middleware("http")
        async def trace(request, call_next):
            response = await call_next(request)
            self.http.append((request.method, request.url.path, response.status_code))
            return response

        async with self.pool.acquire() as conn:
            actual = await conn.fetchval("SELECT current_database()")
            if actual != DB_NAME or not actual.startswith("medtest_"):
                raise RuntimeError("Connected to the wrong database; refusing cleanup")
            await conn.execute('TRUNCATE "user" CASCADE')
            await legal_service.register_documents(conn)
            self.patient = await conn.fetchval(
                'INSERT INTO "user" (name, email, face_label, line_id) '
                "VALUES ('阿美', $1, $2, 'U-patient') RETURNING u_id",
                f"{uuid.uuid4()}@example.invalid", str(uuid.uuid4()))
            for kind, scopes in legal_service.KIND_SCOPES.items():
                if kind not in ("core", "robot"):
                    continue
                doc = legal_service.get_document(kind, "zh-TW")
                await consent_service.record(
                    conn, self.patient, kind=kind, terms_version=config.TERMS_VERSION,
                    language="zh-TW", document_sha256=doc.sha256, source="settings", user_agent="whole-flow",
                    scopes={scope: self.allow_wake or scope in ("core", "robot_camera", "robot_microphone")
                            for scope in scopes})
            self.contact = await conn.fetchval(
                "INSERT INTO family_contacts (u_id, name, relationship, line_id, verified, verified_at, "
                "notify_missed, notify_skipped, notify_taken, notify_emotion) "
                "VALUES ($1, 'Ben', 'family', 'U-family', TRUE, NOW(), TRUE, TRUE, TRUE, TRUE) RETURNING id",
                self.patient)
            await conn.execute(
                "INSERT INTO notification_settings (u_id, remind_after_retries) VALUES ($1, $2)",
                self.patient, self.retries)
            self.device = str(uuid.uuid4())
            token = issue_token(self.device, self.patient)
            await conn.execute(
                "INSERT INTO reachy_device (device_id, u_id, token_hash, auto_record) "
                "VALUES ($1::uuid, $2, $3, FALSE)", self.device, self.patient, hash_token(token))
            self.med = await conn.fetchval(
                "INSERT INTO medication (u_id, med_name, schedule_time, pill_prescribed, pills_remaining, "
                "dose_form, units_per_dose, is_active) "
                "VALUES ($1, 'Acetal', '{}'::jsonb, 30, 30, 'solid_oral', 1, TRUE) RETURNING med_id", self.patient)
            self.dose = await conn.fetchval(
                "INSERT INTO intake (u_id, med_id, intake_time_stamp, intake_stats) "
                "VALUES ($1, $2, NOW(), 'pending') RETURNING intk_id", self.patient, self.med)
        self.transport = httpx.ASGITransport(app=self.server)
        self.client = AppClient("http://robot-server", token, transport=self.transport, clock=self.clock.monotonic)
        face_token = URLSafeTimedSerializer(config.SECRET_KEY).dumps({"u_id": self.patient, "name": "阿美"})
        self.browser = httpx.AsyncClient(base_url="http://robot-server", transport=self.transport,
                                        headers={"Authorization": f"Bearer {face_token}"})
        await self.heartbeat()
        return self

    def stub_hardware(self):
        self.patch.setattr(FaceRecognitionService, "_available", True)
        self.patch.setattr(config, "MED_CLIP_DIR", self.folder / "server-clips")
        target = SimpleNamespace(api_key="test-no-network", voice="coral")
        self.patch.setattr(ai_settings, "live_target", lambda: target)
        audio = io.BytesIO()
        with wave.open(audio, "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(24000)
            wav.writeframes(b"\x00\x00" * 2400)
        self.patch.setattr(med_clips, "render", lambda *a, **kw: audio.getvalue())
        self.patch.setattr(voice_lines, "render_line", lambda *a, **kw: audio.getvalue())
        models = SimpleNamespace(words=True)
        self.patch.setattr(side_talk.Models, "get", lambda: models)
        self.patch.setattr(side_talk.Models, "loaded", lambda: models)

        async def transcribe(*args):
            return {"text": "小慈", "ms": 1}

        self.patch.setattr(side_talk, "transcribe_one", transcribe)
        for line in LINE_IDS:
            path = self.folder / f"{line}.wav"
            path.write_bytes(audio.getvalue())
            self.lines.files[line] = (path, "test-voice")
        play_clip, play, prompt = self.robot.play_clip, self.clips.play, self.clips.play_med_prompt

        def heard_clip(path, *args, **kwargs):
            self.heard.append(Path(path).stem)
            return play_clip(path, *args, **kwargs)

        def heard_line(line):
            self.heard.append(line)
            return play(line)

        def heard_prompt(med, position=None):
            self.heard.append(f"med_prompt:{med}")
            return prompt(med, position)

        self.robot.play_clip, self.clips.play, self.clips.play_med_prompt = heard_clip, heard_line, heard_prompt

        def line_send(*args, **kwargs):
            self.direct_line.append((repr(args[1:]), kwargs))
            return {"sent": True}

        for method in ("send_text", "push_messages", "reply_messages"):
            self.patch.setattr(LineService, method, line_send)
        allowed = {row[4][0] for row in socket.getaddrinfo(DB.hostname, DB.port or 5432, type=socket.SOCK_STREAM)}
        connect = socket.socket.connect
        connect_ex = socket.socket.connect_ex

        def local_connect(sock, address, *, original=connect):
            if sock.family in (socket.AF_INET, socket.AF_INET6):
                if address[0] not in allowed or address[1] != (DB.port or 5432):
                    self.outside_calls.append(repr(address))
                    raise RuntimeError(f"Network forbidden in whole-flow test: {address!r}")
            return original(sock, address)

        self.patch.setattr(socket.socket, "connect", local_connect)
        self.patch.setattr(socket.socket, "connect_ex", lambda s, a: local_connect(s, a, original=connect_ex))

        def no_http(*args, **kwargs):
            self.outside_calls.append(repr(args[1:]))
            raise RuntimeError("Only ASGI HTTP and the throwaway PostgreSQL are allowed")

        async def no_async_http(*args, **kwargs):
            return no_http(*args, **kwargs)

        self.patch.setattr(requests.Session, "request", no_http)
        self.patch.setattr(httpx.HTTPTransport, "handle_request", no_http)
        self.patch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", no_async_http)

    async def settle(self):
        deadline = asyncio.get_running_loop().time() + 12
        while True:
            pending = asyncio.all_tasks() - self.before_tasks - {asyncio.current_task()}
            pending = {task for task in pending if not task.done()}
            if not pending:
                return
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                raise RuntimeError(f"Background I/O did not finish: {pending!r}")
            done, pending = await asyncio.wait(pending, timeout=remaining)
            for task in done:
                if not task.cancelled():
                    task.result()

    async def heartbeat(self):
        answer = await self.client.heartbeat(
            {"robot_reachable": True, "landmark_fps": 15, "vision_fps": 2, "companion": False,
             "features": ["wake_call", "family_call"], "microphone_volume": 50},
            camera=self.stream.camera.snapshot())
        assert answer["stop_all"] is False, answer
        if self.slot:
            self.slot.task["microphone"] = answer["microphone"] and not answer.get("mic_muted", False)
            self.slot.chat_rest_seconds = answer["timing_settings"]["chat_rest_seconds"]
        self.last_heartbeat = self.clock.monotonic()

    async def request(self, method, path, **kwargs):
        response = await self.browser.request(method, path, **kwargs)
        if response.is_error:
            raise RuntimeError(f"{method} {path}: {response.status_code} {response.text}")
        await self.settle()
        return response.json()

    async def medicine_time(self):
        await self.request("POST", "/api/reachy/tasks", json={"intk_id": self.dose})
        await self.lease()

    async def lease(self):
        task = await self.client.tasks_next(wait=0)
        if not task:
            raise RuntimeError("The real tasks/next route handed out no visit")
        self.slot = SlotSession(task, app=self.client, robot=self.robot, clips=self.clips, stream=self.stream,
                                voice=self.voice, speaker=FakeSpeaker(robot=self.robot), lines=self.lines,
                                clock=self.clock)
        await self.heartbeat()
        await self.until("SEARCHING")
        await self.tick()  # Attach the observe session and report searching, as runner.run_slot does.

    def see(self, present=True, *, pill=False):
        self.patient_visible = present
        if not self.stream.attached:
            return
        state = monitor_service.registry.sessions[self.stream.attached["session_id"]]
        # FakeStream replaces camera/model inference only. Use the real session's public shape:
        # a ready candidate is advisory; only the robot's confirmation route may change the dose.
        state.identity_hits = 2 if present else 0
        state.identity_status = "verified" if present else "no_face"
        state.verified_at = state.last_activity_at = time.monotonic()
        state.landmark_fps, state.degraded = 15.0, False
        state.last_frame_seq += 1
        if pill:
            assert present and state.mode == "dose" and not state.auto_commit
            state.candidate = {"event_id": str(uuid.uuid4()), "decision": "uncertain", "confidence": 0.6,
                               "created_at": time.monotonic(), "frame_seq": state.last_frame_seq,
                               "ready": True, "degraded": False, "hold_reason": "auto_commit_off",
                               "emotion_probabilities": None, "identity_distance": 0.1, "evidence": {}}
        self.stream.latest = state.public()
        self.stream.latest_at = self.clock.monotonic()
        self.stream.frame_seq = state.last_frame_seq

    async def tick(self):
        if self.stream.attached:
            self.see(self.patient_visible)
        if self.slot and not self.slot.done:
            await asyncio.wait_for(self.slot.tick(), 15)
        await self.settle()
        state = (round(self.clock.monotonic(), 2), self.slot.state, self.slot.status, dict(self.slot.outcomes))
        if not self.states or state[1:] != self.states[-1][1:]:
            self.states.append(state)

    async def wait(self, seconds):
        # Keep wall() at real NOW(): age persisted deadlines and cached wall timestamps backwards,
        # while advancing FakeClock's monotonic time. asyncio/asyncpg keep their real I/O clock.
        remaining = seconds
        while remaining > 0:
            step = min(1.0, remaining)
            delta = timedelta(seconds=step)
            async with self.pool.acquire() as conn, conn.transaction():
                for table, columns in (
                    ("intake", "intake_time_stamp actual_intake_time"),
                    ("reachy_task", "slot_time created_at finished_at expires_at lease_until not_before"),
                    ("dose_confirmation", "created_at reminded_at resolved_at"),
                    ("reachy_device", "last_seen_at"),
                ):
                    fields = ", ".join(f"{col} = {col} - $1::interval" for col in columns.split())
                    await conn.execute(f"UPDATE {table} SET {fields} WHERE u_id = $2", delta, self.patient)
                await conn.execute(
                    "UPDATE reachy_task SET detail = jsonb_set(detail, '{demo_search,started_at}', "
                    "to_jsonb(((detail->'demo_search'->>'started_at')::timestamptz - $1::interval)::text)) "
                    "WHERE u_id = $2 AND detail->'demo_search'->>'started_at' IS NOT NULL", delta, self.patient)
            if self.slot:
                for field in ("expires_at", "slot_time"):
                    if self.slot.task.get(field):
                        self.slot.task[field] = (datetime.fromisoformat(self.slot.task[field]) - delta).isoformat()
            for state in monitor_service.registry.sessions.values():
                state.started_at -= delta
            self.clock.t += step
            remaining -= step
            if self.clock.monotonic() - self.last_heartbeat >= 10:
                await self.heartbeat()
            await self.tick()
            await demo_medicine.sweep()
            await self.settle()

    async def until(self, state, limit=20):
        for _ in range(limit * 2):
            if self.slot.state == state:
                return
            if self.slot.done:
                break
            await self.wait(0.5)
        assert self.slot.state == state, f"Wanted {state}, got {self.slot.state}"

    async def find_patient(self):
        self.see()
        await self.until("WATCHING")
        await self.tick()  # The listener is now active in this dose session.

    async def pill_seen(self):
        self.see(pill=True)
        await self.tick()
        await self.until("AWAIT_FAMILY")
        await self.tick()
        await self.check(status="pending_confirmation")

    async def family_says(self, answer):
        async with self.pool.acquire() as conn:
            confirmation = await conn.fetchval(
                "SELECT confirmation_id FROM dose_confirmation WHERE u_id = $1 AND resolution IS NULL "
                "ORDER BY created_at DESC LIMIT 1", self.patient)
            assert confirmation is not None, "The robot never asked family"
            result = await dose_confirmation.resolve(conn, str(confirmation), self.contact, answer)
            assert result["status"] == "resolved" and result["intk_ids"] == [self.dose], result
        await self.wait(3.1)

    async def snapshot(self):
        async with self.pool.acquire() as conn:
            return {"intake": [dict(r) for r in await conn.fetch("SELECT * FROM intake ORDER BY intk_id")],
                    "tasks": [dict(r) for r in await conn.fetch("SELECT * FROM reachy_task ORDER BY created_at")],
                    "outbox": [dict(r) for r in await conn.fetch(
                        "SELECT kind, recipient_line_id, payload FROM notification_outbox ORDER BY outbox_id")],
                    "notifications": [dict(r) for r in await conn.fetch("SELECT * FROM notification")]}

    async def check(self, *, status, lines=None, messages=None):
        await self.settle()
        data = await self.snapshot()
        assert [row["intake_stats"] for row in data["intake"]] == [status], data
        if lines is not None:
            assert self.heard == lines, {"expected": lines, "heard": self.heard}
        if messages is not None:
            got = Counter((r["kind"], r["recipient_line_id"]) for r in data["outbox"])
            assert got == Counter(messages), data["outbox"]
        assert not self.direct_line, f"Notification bypassed outbox: {self.direct_line}"
        assert not self.outside_calls, f"Attempted external I/O: {self.outside_calls}"
        if self.slot.done:
            assert self.slot.result in ("completed", "medicine_patient_absent", "whole_flow_finished"), self.slot.result
            task = next(row for row in data["tasks"] if str(row["task_id"]) == self.slot.task_id)
            expected = {"completed": "completed", "medicine_patient_absent": "not_found",
                        "whole_flow_finished": "aborted"}[self.slot.result]
            assert task["status"] == expected and task["lease_until"] is None, task
        return data

    async def stop(self):
        if self.slot and not self.slot.done:
            self.slot.stop("whole_flow_finished")
            await self.until("SLEEP")

    async def __aexit__(self, error_type, error, traceback):
        if error is not None:
            print("\nWHOLE FLOW:", json.dumps({"heard": self.heard, "states": self.states,
                  "http": self.http, "database": await self.snapshot(), "outside": self.outside_calls,
                  "direct_line": self.direct_line}, ensure_ascii=False, default=str, indent=2))
        try:
            await self.stop()
            await self.settle()
        finally:
            pending = asyncio.all_tasks() - self.before_tasks - {asyncio.current_task()}
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
            await self.client.aclose()
            await self.browser.aclose()
            await asyncio.wait_for(self.pool.close(), 10)

    @property
    def opening(self):
        return ["dose_search", f"med_prompt:{self.med}", "say_when_done"]


async def patient_takes_the_medicine(flow):
    await flow.medicine_time()
    await flow.find_patient()
    await flow.pill_seen()
    await flow.check(status="pending_confirmation", lines=flow.opening + ["intake_mid"],
                     messages=[("med_reminder", "U-patient"), ("dose_confirm", "U-family")])
    await flow.family_says("taken")
    await flow.until("SLEEP")
    await flow.check(status="taken", lines=flow.opening + ["intake_mid", "family_taken"],
                     messages=[("med_reminder", "U-patient"), ("dose_confirm", "U-family")])


async def family_answers_not_taken_after_a_long_wait(flow):
    await flow.medicine_time()
    await flow.find_patient()
    await flow.pill_seen()
    await flow.wait(46)
    await flow.family_says("not_taken")
    await flow.find_patient()
    assert flow.heard.count("dose_search") == 1
    assert "medicine_not_found" not in flow.heard
    await flow.pill_seen()
    await flow.family_says("taken")
    await flow.until("SLEEP")
    await flow.check(status="taken", lines=flow.opening + ["intake_mid", "family_not_taken",
                     f"med_prompt:{flow.med}", "say_when_done", "intake_mid", "family_taken"],
                     messages=[("med_reminder", "U-patient"), ("dose_confirm", "U-family"),
                               ("dose_confirm", "U-family")])


async def patient_refuses_twice(flow):
    await flow.medicine_time()
    await flow.find_patient()
    flow.voice.refuse()
    await flow.tick()
    await flow.check(status="pending", lines=flow.opening + ["refuse_encourage"],
                     messages=[("med_reminder", "U-patient")])
    flow.voice.refuse()
    await flow.tick()
    await flow.until("SLEEP")
    await flow.check(status="pending", lines=flow.opening + ["refuse_encourage", "retry_limit", "wind_down"],
                     messages=[("med_reminder", "U-patient"), ("dose_event", "U-family")])


async def patient_is_absent_then_calls_xiaoci(flow):
    await flow.medicine_time()
    for call in range(3):
        await flow.until("SLEEP", limit=40)
        if call < 2:
            await flow.wait(11)
            await flow.lease()
    absent = await flow.snapshot()
    absent_lines = list(flow.heard)
    answer = await flow.client.wake(b"\x00\x00" * 16000, "zh-TW", "小慈", str(uuid.uuid4()))
    assert answer.status == 200, answer
    await flow.lease()
    assert flow.slot.task.get("medicine_wake") is True, flow.slot.task
    await flow.find_patient()
    resumed = await flow.snapshot()
    assert absent_lines.count("dose_search") == 3, absent_lines
    await flow.check(status="pending", lines=absent_lines + flow.opening)
    texts = [message.get("text", "") for row in resumed["outbox"] if row["recipient_line_id"] == "U-family"
             for message in json.loads(row["payload"])["messages"]]
    dose = absent["intake"][0]["intake_stats"]
    assert dose == "pending", absent["intake"]
    assert texts == ["用藥提醒：阿美還沒有吃藥。小慈找了3次都沒有找到人，請您聯絡關心一下。\n"
                     "藥物：Acetal\n阿美回來後說「小慈」，就可以繼續這次服藥。"], texts


async def skipped_doses_are_never_praised(flow):
    await flow.medicine_time()  # Already leased: exercise the robot's real refresh after a dashboard change.
    await flow.request("PATCH", f"/api/medications/intake/{flow.dose}", json={"status": "skipped"})
    flow.see()
    await flow.until("SLEEP")
    assert "already_taken" not in flow.heard
    await flow.check(status="skipped", lines=["dose_search"], messages=[("med_reminder", "U-patient")])


async def overdue_dose_is_protected_only_while_the_visit_runs(flow):
    await flow.medicine_time()
    await flow.find_patient()
    async with flow.pool.acquire() as conn:
        # overdue_dose() in test_flow_jobs_db.py: age the schedule/counters, never the outcome.
        await conn.execute("UPDATE intake SET intake_time_stamp = NOW() - INTERVAL '35 minutes', "
                           "missed_reminders_sent = 3, reminder_sent = TRUE WHERE intk_id = $1", flow.dose)
        assert await conn.fetchval("SELECT status = 'in_progress' AND lease_until > NOW() "
                                   "FROM reachy_task WHERE task_id = $1::uuid", flow.slot.task_id)
    before = await flow.snapshot()
    await missed_dose_job.check_missed_doses()
    assert await flow.snapshot() == before
    await flow.check(status="pending", lines=flow.opening, messages=[("med_reminder", "U-patient")])
    await flow.stop()
    async with flow.pool.acquire() as conn:
        assert await conn.fetchval("SELECT lease_until IS NULL FROM reachy_task WHERE task_id = $1::uuid",
                                   flow.slot.task_id)
    await missed_dose_job.check_missed_doses()
    await flow.check(status="missed", lines=flow.opening,
                     messages=[("med_reminder", "U-patient"), ("missed_alert", "U-family"), ("other", "U-patient")])


@pytest.mark.parametrize("story", [
    patient_takes_the_medicine,
    family_answers_not_taken_after_a_long_wait,
    patient_refuses_twice,
    patient_is_absent_then_calls_xiaoci,
    skipped_doses_are_never_praised,
    overdue_dose_is_protected_only_while_the_visit_runs,
], ids=lambda story: story.__name__)
def test_whole_medicine_flow(monkeypatch, tmp_path, story):
    async def scenario():
        absent = story is patient_is_absent_then_calls_xiaoci
        async with WholeFlow(monkeypatch, tmp_path, wake=absent, retries=3) as flow:
            await story(flow)
    asyncio.run(scenario())
