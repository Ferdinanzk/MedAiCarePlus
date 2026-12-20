"""One robot/server acceptance test, seven stories and a few shorter ones. Run scripts/whole-flow-test.sh.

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
import cv2
import httpx
import numpy as np
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from itsdangerous import URLSafeTimedSerializer
import requests

from app import config, database
from app.jobs import missed_dose_job
from app.routers import api_device, api_medications, api_reachy
from app.services import (ai_settings, consent_service, demo_medicine, dose_confirmation,
                          legal_service, med_clips, monitor_service, side_talk, voice_lines, wake)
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
        self.audience = 0       # so many people stand in view instead of the patient (look_at_the_audience) ...
        self.look_alikes = ()   # ... and these of them match the patient's face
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

    async def look_at_the_audience(self):
        """One real face check of the camera session; only the models are replaced. The first three people stand near
        enough for the landmark model too."""
        registry = monitor_service.registry
        state = registry.sessions[self.stream.attached["session_id"]]
        people = [{"label": state.face_label if i in self.look_alikes else "Unknown", "distance": 0.2,
                   "box": [5 + 94 * (i % 5), 10 + 120 * (i // 5), 80 - 2 * i, 80 - 2 * i]} for i in range(self.audience)]
        faces = [{"box": [x / 480, y / 360, w / 480, h / 360], "points": [[x / 480, y / 360]] * 9}
                 for x, y, w, h in (face["box"] for face in people[:3])]

        def identify_faces(frame, choose):
            return {"faces": [people[i] for i in choose([face["box"] for face in people])], "error": None,
                    "boxes": [face["box"] for face in people]}

        self.patch.setattr(FaceRecognitionService, "get_instance",
                           lambda: SimpleNamespace(identify_faces=identify_faces))
        seq = state.last_frame_seq + 1
        state.verified_at -= 0.5   # a check is due twice a second; the fake clock runs ahead of the server's
        await registry.landmarks(state, {"frame_seq": seq, "timestamp": self.clock.monotonic(), "width": 480,
                                         "height": 360, "faces": faces, "poses": [], "hands": []})
        frame = cv2.imencode(".jpg", np.zeros((360, 480, 3), dtype=np.uint8))[1].tobytes()
        self.stream.latest = await registry.vision(state, seq, frame, None)
        self.stream.latest_at, self.stream.frame_seq = self.clock.monotonic(), seq

    async def tick(self):
        if self.stream.attached and self.audience:
            await self.look_at_the_audience()
        elif self.stream.attached:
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
    answer = await flow.client.wake(b"\x00\x00" * int(wake.RATE * wake.MAX_SECONDS), "zh-TW", "小慈", str(uuid.uuid4()))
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


async def audience_is_asked_to_step_back_and_the_patient_is_found(flow):
    """19 Dec 2026: at the presentation of 18 Dec 小慈 searched a full room in silence. Two of these ten people match
    the patient's face, the last one far down the row: nobody is found, and the line is said all the same. Then a
    crowd steps in front of the patient during the watch."""
    await flow.medicine_time()
    flow.audience, flow.look_alikes = 10, (0, 9)
    await flow.wait(8)
    assert flow.slot.state == "SEARCHING"
    await flow.check(status="pending", lines=["dose_search", "too_many_people"])   # once, and the search goes on
    flow.audience = 0
    await flow.find_patient()
    await flow.wait(4)   # the first crowd has been gone for 3 s: the line may be said once more
    flow.audience, flow.look_alikes = 8, ()
    await flow.wait(9)
    assert flow.slot.state == "WATCHING"
    lines = ["dose_search", "too_many_people", *flow.opening[1:], "too_many_people"]
    await flow.check(status="pending", lines=lines)
    flow.audience = 0
    flow.see()
    await flow.wait(1)
    await flow.pill_seen()
    await flow.check(status="pending_confirmation", lines=[*lines, "intake_mid"],
                     messages=[("med_reminder", "U-patient"), ("dose_confirm", "U-family")])


async def skipped_doses_are_never_praised(flow):
    await flow.medicine_time()  # Already leased: exercise the robot's real refresh after a dashboard change.
    await flow.request("PATCH", f"/api/medications/intake/{flow.dose}", json={"status": "skipped"})
    flow.see()
    await flow.until("SLEEP")
    assert "already_taken" not in flow.heard
    await flow.check(status="skipped", lines=["dose_search"], messages=[("med_reminder", "U-patient")])


async def late_skip_never_undoes_a_recorded_dose(flow):
    await patient_takes_the_medicine(flow)
    before = await flow.snapshot()
    # A dashboard that still shows the dose as open
    answer = await flow.browser.patch(f"/api/medications/intake/{flow.dose}", json={"status": "skipped"})
    assert (answer.status_code, answer.json()) == (409, {"detail": "already_taken"})
    assert await flow.snapshot() == before
    async with flow.pool.acquire() as conn:
        assert await conn.fetchval("SELECT pills_remaining FROM medication WHERE med_id = $1", flow.med) == 29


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
    audience_is_asked_to_step_back_and_the_patient_is_found,
    skipped_doses_are_never_praised,
    late_skip_never_undoes_a_recorded_dose,
    overdue_dose_is_protected_only_while_the_visit_runs,
], ids=lambda story: story.__name__)
def test_whole_medicine_flow(monkeypatch, tmp_path, story):
    async def scenario():
        absent = story is patient_is_absent_then_calls_xiaoci
        async with WholeFlow(monkeypatch, tmp_path, wake=absent, retries=3) as flow:
            await story(flow)
    asyncio.run(scenario())


@pytest.mark.parametrize("rollback", [False, True], ids=["playback", "start_rollback"])
def test_reminder_opening_delivery(monkeypatch, tmp_path, rollback):
    """R8: the real text opening reports playback; a rolled-back start still falls back to LINE."""
    from app.services import reminders

    async def scenario():
        async with WholeFlow(monkeypatch, tmp_path, wake=True) as flow:
            await flow.medicine_time()
            reminder_id = str(uuid.uuid4())
            async with flow.pool.acquire() as conn:
                await conn.execute(
                    "INSERT INTO reminder (reminder_id, u_id, text, due_at, fired_at, status, task_id) "
                    "VALUES ($1::uuid, $2, 'A reminder: call your daughter.', NOW(), NOW(), "
                    "'queued_robot', $3::uuid)", reminder_id, flow.patient, flow.slot.task_id)
                await conn.execute(
                    "UPDATE reachy_task SET detail = COALESCE(detail, '{}'::jsonb) || $2::jsonb "
                    "WHERE task_id = $1::uuid", flow.slot.task_id,
                    json.dumps({"reminder": {"reminder_id": reminder_id}}))

            async def status():
                async with flow.pool.acquire() as conn:
                    row = await conn.fetchrow(
                        "SELECT status, delivered_via FROM reminder WHERE reminder_id = $1::uuid", reminder_id)
                    return tuple(row)

            if rollback:
                add_turn = api_device._add_turn

                async def fail_after_insert(*args, **kwargs):
                    await add_turn(*args, **kwargs)
                    raise RuntimeError("opening insert failed")

                monkeypatch.setattr(api_device, "_add_turn", fail_after_insert)
                with pytest.raises(RuntimeError, match="opening insert failed"):
                    await flow.client.conversation_start(flow.slot.task_id, "zh-TW", companion=True)
                assert await status() == ("queued_robot", None)
                async with flow.pool.acquire() as conn:
                    assert await conn.fetchval("SELECT count(*) FROM conversation") == 0
                    assert await conn.fetchval("SELECT count(*) FROM conversation_turn") == 0
                    await conn.execute(
                        "UPDATE reminder SET fired_at = NOW() - $2 * INTERVAL '1 second' "
                        "WHERE reminder_id = $1::uuid", reminder_id, reminders.ROBOT_WAIT_SECONDS + 1)
                await reminders.sweep()
                assert await status() == ("fired", "line")
                async with flow.pool.acquire() as conn:
                    assert await conn.fetchval(
                        "SELECT count(*) FROM notification_outbox WHERE dedupe_key = $1",
                        f"reminder:{reminder_id}") == 1
            else:
                report = flow.client.conversation_turn_metrics
                receipts = []

                async def playback(cid, turn_id, metrics):
                    assert await status() == ("queued_robot", None)
                    receipts.append((cid, turn_id))
                    await report(cid, turn_id, metrics)
                    await report(cid, turn_id, metrics)   # a retried receipt is harmless
                    assert await status() == ("fired", "robot_text")
                    return True

                monkeypatch.setattr(flow.client, "conversation_turn_metrics", playback)
                await flow.slot._open_chat()
                assert len(receipts) == 1
                async with flow.pool.acquire() as conn:
                    server = await conn.fetchval(
                        "SELECT metrics->'server' FROM conversation_turn WHERE turn_id = $1", receipts[0][1])
                    server = json.loads(server) if isinstance(server, str) else server
                    assert server["reminder_id"] == reminder_id and server["reminder_said"] is True
    asyncio.run(scenario())


def test_face_alert_and_robot_checkin_share_emotion_cooldown(monkeypatch, tmp_path):
    from app.jobs import emotion_alert_job
    from app.services import after_chat

    async def scenario():
        async with WholeFlow(monkeypatch, tmp_path, wake=True) as flow:
            await flow.medicine_time()
            await flow.slot._open_chat()
            async with flow.pool.acquire() as conn:
                await conn.execute("UPDATE family_contacts SET verified=TRUE, notify_emotion=TRUE WHERE u_id=$1",
                                   flow.patient)
                await conn.execute(
                    "INSERT INTO emotion (u_id, emotion_type, emotion_score, time_stamp) "
                    "VALUES ($1, 'Sad', 0.9, NOW())", flow.patient)
            await emotion_alert_job.check_negative_emotions()
            async with flow.pool.acquire() as conn, conn.transaction():
                before = await conn.fetchval(
                    "SELECT count(*) FROM notification_outbox WHERE u_id=$1 AND kind='emotion_alert'", flow.patient)
                assert before > 0
                await conn.execute(
                    "UPDATE notification_outbox SET created_at=NOW() - INTERVAL '10 minutes' "
                    "WHERE u_id=$1 AND kind='emotion_alert'", flow.patient)
                cid = await conn.fetchval("SELECT conversation_id::text FROM conversation WHERE u_id=$1",
                                          flow.patient)
                assert await after_chat._notify_sad_mood(conn, flow.patient, cid, "Amy", "en") == 0
                assert await conn.fetchval(
                    "SELECT count(*) FROM notification_outbox WHERE u_id=$1 AND kind='emotion_alert'",
                    flow.patient) == before
    asyncio.run(scenario())


def test_checkin_lookup_for_another_day_does_not_share_backstop_answer(monkeypatch, tmp_path):
    from app.services.tool_registry import INTENT_SHARE_SECONDS, ServerCareBackend, ToolRegistry

    async def scenario():
        async with WholeFlow(monkeypatch, tmp_path, wake=True) as flow:
            await flow.medicine_time()
            await flow.slot._open_chat()
            async with flow.pool.acquire() as conn:
                cid = await conn.fetchval("SELECT conversation_id::text FROM conversation WHERE u_id=$1",
                                          flow.patient)
            backend = ServerCareBackend(flow.patient, cid, None, "en", pool=lambda: flow.pool)
            now = [100.0]
            registry = ToolRegistry(flow.robot, backend, clock=lambda: now[0])
            today = await registry.run_intent("get_medication_schedule", {"time_scope": "today"})
            now[0] += INTENT_SHARE_SECONDS / 2
            tomorrow = await registry.execute("get_medication_schedule", {"time_scope": "tomorrow"})
            assert today["ok"] and tomorrow["ok"]
            assert today["result"]["time_scope"] == "today"
            assert tomorrow["result"]["time_scope"] == "tomorrow"
            assert today["result"]["date"] != tomorrow["result"]["date"]
            assert await registry.execute("get_medication_schedule", {"time_scope": " TODAY "}) is today
    asyncio.run(scenario())


def test_family_hears_when_robot_reports_retry_limit(monkeypatch, tmp_path):
    from medcare_reachy.bridge.session import FAMILY_RETRY_LIMIT
    from app.services import line_pause

    async def scenario():
        async with WholeFlow(monkeypatch, tmp_path) as flow:
            await flow.medicine_time()
            await flow.find_patient()
            await flow.pill_seen()
            for _ in range(FAMILY_RETRY_LIMIT):
                await flow.family_says("not_taken")
                await flow.find_patient()
                await flow.pill_seen()
            monkeypatch.setitem(line_pause._state, "paused", True)
            await flow.family_says("not_taken")
            await flow.until("SLEEP")
            data = await flow.check(status="pending")
            assert "retry_limit" in flow.heard
            alerts = [row for row in data["outbox"] if row["kind"] == "missed_alert"]
            assert len(alerts) == 1 and alerts[0]["recipient_line_id"] == "U-family"
            text = json.loads(alerts[0]["payload"])["messages"][0]["text"]
            assert "家人回覆還沒吃" in text and "請您協助阿美吃藥" in text
            task = next(row for row in data["tasks"] if str(row["task_id"]) == flow.slot.task_id)
            detail = json.loads(task["detail"]) if isinstance(task["detail"], str) else task["detail"]
            from app.services import reachy_tasks
            await reachy_tasks.set_status(flow.patient, flow.device, flow.slot.task_id, "completed", detail)
            again = await flow.snapshot()
            assert len([row for row in again["outbox"] if row["kind"] == "missed_alert"]) == 1
    asyncio.run(scenario())



@pytest.mark.parametrize("goodbye", ["我累了，下次再聊", "xiao晚安", "小次晚安",
                                     "that's all, 小慈晚安", "that’s all, 小次晚安"])
def test_pill_watch_text_chat_starts_silently_and_ends(monkeypatch, tmp_path, goodbye):
    """The new robot's watch request uses the existing authenticated text-chat routes."""
    from app.services import conversation

    async def scenario():
        async with WholeFlow(monkeypatch, tmp_path, wake=True) as flow:   # check-in consent
            await flow.medicine_time()
            calls = []

            async def no_opening(*args, **kwargs):
                calls.append((args, kwargs))
                raise AssertionError("watch start must not call the opening model")

            monkeypatch.setattr(conversation, "open_dose_status", no_opening)
            opened = await flow.client._request("POST", "/api/device/conversations", json={
                "task_id": flow.slot.task_id, "language": "en", "watch": True})
            cid = opened["conversation_id"]
            assert opened == {"conversation_id": cid, "reply": "", "speech_text": "",
                              "reply_turn_id": None, "end": False, "risk": False}
            await flow.settle()
            async with flow.pool.acquire() as conn:
                row = await conn.fetchrow("SELECT watch, companion FROM conversation WHERE conversation_id=$1::uuid", cid)
                assert row["watch"] and not row["companion"]
                assert await conn.fetchval(
                    "SELECT count(*) FROM conversation_turn WHERE conversation_id=$1::uuid", cid) == 0
            assert calls == []
            answer = await flow.client.conversation_turn(cid, goodbye)
            assert answer["end"] and not answer["risk"]
            await flow.client.conversation_end(cid, "goodbye")
            async with flow.pool.acquire() as conn:
                assert await conn.fetchval(
                    "SELECT ended_at IS NOT NULL FROM conversation WHERE conversation_id=$1::uuid", cid)
                assert await conn.fetchval(
                    "SELECT count(*) FROM conversation_turn WHERE conversation_id=$1::uuid", cid) == 2

    asyncio.run(scenario())

def test_patient_talks_during_the_pill_watch_and_gets_a_short_reply(monkeypatch, tmp_path):
    """The owner's decision of 6 Dec 2026: words other than "I'm done" during the watch get a short reply through the
    text chat started with watch=True; the dose flow goes on as before, and the watch chat ends with the watch."""
    async def scenario():
        async with WholeFlow(monkeypatch, tmp_path, wake=True) as flow:   # check-in consent
            await flow.medicine_time()
            await flow.find_patient()
            flow.voice.watch_words = "今天的藥好苦喔"
            await flow.tick()
            await flow.wait(3)
            async with flow.pool.acquire() as conn:
                chat = await conn.fetchrow(
                    "SELECT conversation_id FROM conversation WHERE u_id = $1 AND watch", flow.patient)
                assert chat is not None, "the robot started no watch chat"
                turns = await conn.fetch(
                    "SELECT role, text FROM conversation_turn WHERE conversation_id = $1 ORDER BY created_at",
                    chat["conversation_id"])
            assert [turn["role"] for turn in turns] == ["patient", "reachy"], turns
            assert turns[0]["text"] == "今天的藥好苦喔" and turns[1]["text"]
            await flow.pill_seen()
            await flow.family_says("taken")
            await flow.until("CHECKIN")   # with check-in consent the after-dose chat follows
            async with flow.pool.acquire() as conn:
                ended = await conn.fetchval(
                    "SELECT end_reason FROM conversation WHERE conversation_id = $1", chat["conversation_id"])
            assert ended == "finished"
            await flow.check(status="taken")

    asyncio.run(scenario())


def test_end_conversation_ends_the_talk_and_never_the_medicine_visit(monkeypatch, tmp_path):
    """The web page's End conversation (19 Dec 2026) in the middle of a medicine visit: the talk during the pill watch
    ends and the watch goes on; a dose waiting for family's answer is not touched; and the chat after the dose is over for
    the robot at the patient's next words, and no other chat opens in that visit."""
    from medcare_reachy.bridge.app_client import SessionLost

    async def scenario():
        async with WholeFlow(monkeypatch, tmp_path, wake=True) as flow:   # check-in consent
            async def running():
                return (await flow.request("GET", "/api/reachy/status"))["chat_id"]

            async def press(chat):
                return (await flow.browser.post("/api/reachy/checkin/end", json={"conversation_id": chat})).json()

            await flow.medicine_time()
            await flow.find_patient()
            flow.voice.watch_words = "今天的藥好苦喔"
            await flow.tick()
            await flow.wait(3)
            talk = await running()
            assert await press(talk) == {"ended": True, "live": False}
            assert await press(talk) == {"detail": "no_chat_running"} and await running() is None
            flow.voice.watch_words = "有沒有糖果"   # the robot learns of it here, and talks no more in this watch
            await flow.tick()
            await flow.wait(3)
            assert flow.slot.state == "WATCHING" and flow.slot.status == "in_progress"
            await flow.check(status="pending", lines=flow.opening)

            await flow.pill_seen()                     # family is asked
            assert await press(talk) == {"detail": "no_chat_running"}
            await flow.check(status="pending_confirmation")
            await flow.family_says("taken")
            await flow.until("CHECKIN")
            await flow.tick()
            chat = await running()
            assert chat is not None and chat != talk
            assert await press(chat) == {"ended": True, "live": False}
            with pytest.raises(SessionLost):
                await flow.client.conversation_start(flow.slot.task_id, "zh-TW", companion=True)
            flow.voice.utterances.append(("小慈你還在嗎", {}))
            await flow.until("SLEEP")
            assert flow.heard[-1] == "wind_down"
            data = await flow.check(status="taken")
            outcomes = json.loads(next(task["detail"] for task in data["tasks"]
                                       if str(task["task_id"]) == flow.slot.task_id))["outcomes"]
            assert str(flow.dose) in outcomes and outcomes["checkin"] == "stopped"   # nothing lost

    asyncio.run(scenario())



@pytest.mark.parametrize("safety_hold", [True, False])
def test_live_pause_preserves_reply_then_barge_in_stores_cut_turn(monkeypatch, tmp_path, safety_hold):
    """A robot-started conversation preserves a held reply, plays it, then marks an accepted cut."""
    from app.services import live_session
    from tests.test_live_relay_chat import FakeRobot as LiveRobot, _pcm

    async def scenario():
        async with WholeFlow(monkeypatch, tmp_path, wake=True) as flow:
            await flow.medicine_time()
            opened = await flow.client._request("POST", "/api/device/conversations", json={
                "task_id": flow.slot.task_id, "language": "en", "watch": True})
            cid = opened["conversation_id"]
            robot = LiveRobot()
            now = [1000.0]
            relay = live_session.LiveRelay(robot, {"device_id": "test", "u_id": flow.patient}, clock=lambda: now[0])
            relay.conversation_id, relay.language = cid, "en"
            relay._armed = True
            relay._reply_due_at = now[0]
            relay._patient = live_session._Group(first=now[0], last=now[0], text="Let me tell you")
            relay._reachy = live_session._Group(first=now[0], last=now[0], text="Go ahead.")

            async def no_face(*args, **kwargs):
                pass

            monkeypatch.setattr(relay, "_mood_from_face", no_face)
            monkeypatch.setattr(relay, "_judge_later", lambda *args: None)
            monkeypatch.setattr(config, "LIVE_ENERGY_GATE", "shadow")
            monkeypatch.setattr(live_session.live_reply_hold, "_hold", safety_hold)
            relay._features = {"barge_in"}
            await relay._on_speech()
            await relay._on_audio(_pcm(3000))
            patient = relay._patient
            if safety_hold:
                now[0] += 0.4
                await relay._on_speech()
                await relay._on_audio(_pcm(3000))   # the rest of the premature reply
                assert robot.audio() == [] and relay._patient is patient
                assert not relay._segment.dropped and relay._segment.queue
                now[0] += live_session.HOLD_SECONDS
                # Becoming eligible is not a played reply: a fresh onset while another
                # robot message holds the connection must preserve every queued frame.
                await relay._send_lock.acquire()
                draining = asyncio.create_task(relay._drain(relay._segment))
                await asyncio.sleep(0)
                assert relay._segment.released_at is None
                await relay._on_speech()
                relay._send_lock.release()
                await draining
            # It never waits for quiet (13 Dec 2026), and without the safety hold it plays at once.
            assert robot.audio() == [_pcm(3000)] * (2 if safety_hold else 1)
            assert not robot.json("flush") and not relay._segment.interrupted
            await relay._on_speech()
            assert robot.json("flush")[-1]["reason"] == "barge_in"
            await relay._store_groups()
            async with flow.pool.acquire() as conn:
                stored = await conn.fetchval(
                    "SELECT metrics FROM conversation_turn WHERE conversation_id=$1::uuid AND role='reachy'", cid)
                stored = json.loads(stored) if isinstance(stored, str) else stored
                assert stored["live"]["cut"] and not stored["live"].get("suppressed")
            assert "held_dropped" not in relay._live_summary(None)
            await flow.client.conversation_end(cid, "stopped")

    asyncio.run(scenario())
