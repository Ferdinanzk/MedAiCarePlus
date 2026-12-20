import asyncio
import sys
import time
import types
from decimal import Decimal

import cv2
import numpy as np
import pytest

# The repository unit tests use a fake pool and do not require a PostgreSQL
# driver. Keep collection runnable on a lightweight developer Python too.
_asyncpg_stub = types.ModuleType("asyncpg")
_asyncpg_stub.Pool = object
sys.modules.setdefault("asyncpg", _asyncpg_stub)

from app.services import intake_repository
from app.services.monitor_service import MonitorRegistry, select_owned_observations
import dose_facts


def _jpeg():
    ok, encoded = cv2.imencode(".jpg", np.zeros((100, 100, 3), dtype=np.uint8))
    assert ok
    return encoded.tobytes()


def _packet(frame_seq):
    return {
        "frame_seq": frame_seq,
        # Realistic capture clock: the browser worker runs at ~15 fps and the
        # server-side frame-rate gate blocks auto-commit below 12 fps.
        "timestamp": frame_seq / 15,
        "width": 100,
        "height": 100,
        "faces": [{
            "box": [0.1, 0.1, 0.4, 0.4],
            "points": [[0.3, 0.3]] * 9,
        }],
        "poses": [{
            "nose": [0.3, 0.3],
            "shoulders": [[0.2, 0.5], [0.4, 0.5]],
            "wrists": [],
        }],
        "hands": [],
    }


def _hand(x=0.2, y=0.6):
    return [[x, y]] * 13


class _Detector:
    async def process_frame(self, *args, **kwargs):
        return {"stage": "WAITING", "decision": "none", "frame_seq": args[-1]["frame_seq"]}

    async def end_session(self, *args, **kwargs):
        return None


class _Faces:
    def identify_faces(self, frame, choose):
        return {
            "faces": [{"label": "pearl", "distance": 0.2, "box": [10, 10, 40, 40]}],
            "error": None,
            "boxes": [[10, 10, 40, 40]],
        }


class _Emotion:
    def predict_crop(self, crop):
        return {"detected": True, "label": "happy", "probabilities": {"happy": 1.0}}


def test_vision_uses_matching_landmark_snapshot_when_newer_packets_arrive(monkeypatch):
    from app.services import monitor_service as service

    monkeypatch.setattr(service.IntakeDetectionService, "get_instance", classmethod(lambda cls: _Detector()))
    monkeypatch.setattr(service.FaceRecognitionService, "get_instance", classmethod(lambda cls: _Faces()))
    monkeypatch.setattr(service.EmotionService, "get_instance", classmethod(lambda cls: _Emotion()))

    async def scenario():
        registry = MonitorRegistry()
        state = registry.start(7, 11, "Pearl", "Pearl")
        # Seed an exact frame packet, then let a much newer landmark request
        # arrive while face recognition is still running.
        await registry.landmarks(state, _packet(1))
        state.packets[1] = _packet(1)
        state.last_frame_seq = 1

        original = _Faces.identify_faces

        def delayed(self, frame, choose):
            time.sleep(0.03)
            return original(self, frame, choose)

        _Faces.identify_faces = delayed
        try:
            task = asyncio.create_task(registry.vision(state, 1, _jpeg(), lambda *_: None))
            await asyncio.sleep(0.005)
            await registry.landmarks(state, _packet(10))
            result = await task
        finally:
            _Faces.identify_faces = original
        assert result["identity_status"] == "verifying"
        assert state.identity_hits == 1

    asyncio.run(scenario())


def test_stale_candidate_expires_on_landmark_request_without_vision(monkeypatch):
    from app.services import monitor_service as service

    monkeypatch.setattr(service.IntakeDetectionService, "get_instance", classmethod(lambda cls: _Detector()))

    async def scenario():
        state = MonitorRegistry().start(7, 11, "Pearl", "Pearl")
        state.candidate = {"event_id": "expired", "created_at": time.monotonic() - 6, "ready": False}
        await service.registry.landmarks(state, _packet(1))
        assert state.candidate is None

    asyncio.run(scenario())


def test_owned_observations_handle_a_crowd_a_twin_pose_and_a_second_body_over_the_face():
    """3 Nov 2026: the rule no longer refuses a frame for being crowded (4 poses, 8 hands), and a pose a hair
    from the patient's is the patient seen twice. A second body with its nose in the face box as near its
    centre as the patient's still can't be told apart: the face is kept and no hand is owned."""
    packet = _packet(1)
    faces, target = packet["faces"], packet["faces"][0]["box"]          # box [0.1, 0.1, 0.4, 0.4], centre (0.3, 0.3)
    patient = {"nose": [0.3, 0.3], "shoulders": [[0.2, 0.5], [0.4, 0.5]], "wrists": [[0.3, 0.6, 0.9]]}
    hand = [[0.3, 0.6]] * 13
    twin = {"nose": [0.31, 0.31], "shoulders": [[0.22, 0.5], [0.38, 0.5]], "wrists": []}
    selected = select_owned_observations(faces, [patient, twin], [hand], target)
    assert selected is not None and selected["hands"] == [hand]
    crowd = [{"nose": [0.9, 0.9], "shoulders": [[0.8, 0.95], [1.0, 0.95]], "wrists": [[0.9, 0.99, 0.9]]}] * 3
    many = [[[0.9, 0.99]] * 13] * 7
    selected = select_owned_observations(faces, [patient] + crowd, [hand] + many, target)
    assert selected is not None and selected["hands"] == [hand]
    near = dict(patient, nose=[0.24, 0.3])
    far = {"nose": [0.36, 0.3], "shoulders": [[0.5, 0.7], [0.7, 0.7]], "wrists": [[0.3, 0.6, 0.9]]}
    selected, reason = select_owned_observations(faces, [near, far], [hand], target, explain=True)
    assert selected is not None and selected["hands"] == [] and reason == "two_bodies"


def test_candidate_requires_fresh_identity_match_before_commit(monkeypatch):
    from app.services import monitor_service as service

    class CountingFaces(_Faces):
        calls = 0

        def identify_faces(self, frame, choose):
            self.calls += 1
            return super().identify_faces(frame, choose)

    faces = CountingFaces()
    monkeypatch.setattr(service.IntakeDetectionService, "get_instance", classmethod(lambda cls: _Detector()))
    monkeypatch.setattr(service.FaceRecognitionService, "get_instance", classmethod(lambda cls: faces))
    monkeypatch.setattr(service.EmotionService, "get_instance", classmethod(lambda cls: _Emotion()))

    async def scenario():
        registry = MonitorRegistry()
        state = registry.start(7, 11, "Pearl", "Pearl")
        # ~1.5 s of landmark capture at 15 fps satisfies the frame-rate gate.
        seq = 23
        for frame_seq in range(1, seq + 1):
            await registry.landmarks(state, _packet(frame_seq))
        packet = state.packets[seq]
        state.identity_hits = 2
        state.identity_frame_seq = 0
        state.verified_at = time.monotonic()
        state.target_box = packet["faces"][0]["box"]
        state.candidate = {
            "event_id": "fresh", "decision": "confirmed", "confidence": .9,
            "created_at": time.monotonic(), "frame_seq": seq,
            "emotion_probabilities": None, "identity_distance": .2, "ready": False,
        }
        commits = []

        async def commit(state, candidate, method):
            commits.append((candidate["event_id"], method))
            return {"event_id": candidate["event_id"], "status": "taken"}

        await registry.vision(state, seq, _jpeg(), commit)
        assert faces.calls == 1
        assert commits == [("fresh", "auto")]
        assert state.identity_frame_seq == seq

    asyncio.run(scenario())


def test_registry_replaces_and_prunes_detector_sessions(monkeypatch):
    from app.services import monitor_service as service

    detector = _Detector()
    monkeypatch.setattr(service.IntakeDetectionService, "get_instance", classmethod(lambda cls: detector))

    async def scenario():
        registry = MonitorRegistry()
        old = registry.start(7, 11, "Pearl", "Pearl")
        current = await registry.replace(7, 12, "Pearl", "Pearl")
        assert old.ended
        assert old.session_id not in registry.sessions
        assert registry.by_user[7] == current.session_id
        await registry.end(current)
        assert current.session_id not in registry.sessions
        assert 7 not in registry.by_user

    asyncio.run(scenario())


class _Transaction:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False


class _Connection:
    def __init__(self):
        self.executed = []
        self.intakes = {9: {"u_id": 7, "intake_stats": "taken"}}

    def transaction(self):
        return _Transaction()

    async def fetchrow(self, query, *args):
        if "FROM intake" in query:
            return {"intk_id": 9, "med_id": 4, "intake_stats": "taken", "units_taken": Decimal("0.50")}
        raise AssertionError(f"unexpected query: {query}")

    async def execute(self, query, *args):
        self.executed.append((query, args))

    async def fetch(self, query, *args):
        self.executed.append((query, args))
        changed = dose_facts.move(query, args, self.intakes)
        assert changed is not None, query
        return changed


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


def test_manual_status_correction_retires_monitor_event(monkeypatch):
    conn = _Connection()
    monkeypatch.setattr(intake_repository, "get_pool", lambda: _Pool(conn))
    # A skip is no correction: it is for an open dose only, and nothing is written (tests/test_dose_requests_db.py).
    with pytest.raises(ValueError, match="already_taken"):
        asyncio.run(intake_repository.transition_intake(7, 9, "skipped"))
    assert conn.executed == []
    result = asyncio.run(intake_repository.transition_intake(7, 9, "pending"))
    assert result == {"intk_id": 9, "status": "pending", "changed": True}
    status_sql = next(query for query, _ in conn.executed if "UPDATE intake SET intake_stats" in query)
    assert "intake_stats = 'pending'" in status_sql
    assert conn.intakes[9]["intake_stats"] == "pending"
    assert any("UPDATE monitor_event SET outcome='rejected'" in query for query, _ in conn.executed)
    # Undoing the taken dose puts back exactly what it removed (half a tablet here).
    restore = next(args for query, args in conn.executed if "pills_remaining=pills_remaining+" in query)
    assert restore == (4, Decimal("0.50"))


def test_stranger_proof_is_one_usable_face_that_is_not_the_patient(monkeypatch):
    """30 Nov 2026: an unknown face counts too (the user: on mismatch say the not-the-patient line); still exactly one
    face of at least the size floor, and no error. Two or more are a crowd (19 Dec 2026, tests/test_crowd.py)."""
    from app.services import monitor_service as service
    monkeypatch.setattr(service.IntakeDetectionService, "get_instance", classmethod(lambda cls: _Detector()))
    monkeypatch.setattr(service.EmotionService, "get_instance", classmethod(lambda cls: _Emotion()))
    other = {"label": "someone_else", "distance": .2, "box": [10, 10, 40, 40]}
    patient = dict(other, label="pearl")

    async def scenario():
        registry = MonitorRegistry()
        # Each case uses a fresh session: test the field without changing today's status semantics.
        cases = [
            ([other], None, True, "mismatch"),
            ([dict(other, label="Unknown")], None, True, "mismatch"),
            ([dict(other, distance=.31)], None, True, "mismatch"),
            ([dict(other, distance=float("nan"))], None, True, "mismatch"),
            ([dict(other, distance=None)], None, True, "mismatch"),
            ([dict(other, box=[10, 10, 6, 40])], None, False, "mismatch"),
            ([dict(other, box=[10, 10, 40, 6])], None, False, "mismatch"),
            ([other], "recognition failed", False, "mismatch"),
            ([], None, False, "searching"),
            ([patient, patient], None, False, "mismatch"),
            ([other, dict(other, label="third_person")], None, False, "mismatch"),
            ([patient], None, False, "verifying"),
            ([patient, other], None, False, "verifying"),
        ]
        for i, (faces, error, stranger, status) in enumerate(cases):
            class Faces:
                def identify_faces(self, frame, choose):
                    return {"faces": faces, "error": error, "boxes": [face["box"] for face in faces]}
            monkeypatch.setattr(service.FaceRecognitionService, "get_instance", classmethod(lambda cls: Faces()))
            state = registry.start(100 + i, 200 + i, "Pearl", "Pearl")
            await registry.landmarks(state, _packet(1))
            result = await registry.vision(state, 1, _jpeg(), lambda *_: None)
            assert result["identity_status"] == status, i
            assert result["stranger_frame_seq"] == (1 if stranger else None), i
    asyncio.run(scenario())


def test_stranger_proof_tracks_recognition_not_new_landmarks_and_expires(monkeypatch):
    from app.services import monitor_service as service
    monkeypatch.setattr(service.IntakeDetectionService, "get_instance", classmethod(lambda cls: _Detector()))
    faces = [{"label": "someone_else", "distance": .2, "box": [10, 10, 40, 40]}]
    class Faces:
        def identify_faces(self, frame, choose):
            return {"faces": faces, "error": None, "boxes": [face["box"] for face in faces]}
    monkeypatch.setattr(service.FaceRecognitionService, "get_instance", classmethod(lambda cls: Faces()))

    async def scenario():
        registry = MonitorRegistry()
        state = registry.start(7, 11, "Pearl", "Pearl")
        await registry.landmarks(state, _packet(1))
        result = await registry.vision(state, 1, _jpeg(), lambda *_: None)
        assert result["stranger_frame_seq"] == 1
        await registry.landmarks(state, _packet(2))
        assert state.public()["frame_seq"] == 2
        assert state.public()["stranger_frame_seq"] == 1
        state.stranger_at -= 2
        assert state.public()["stranger_frame_seq"] is None
        # Slow recognition cannot refresh an old captured frame's evidence.
        state.packet_times[2] -= 2
        assert (await registry.vision(state, 2, _jpeg(), lambda *_: None))["stranger_frame_seq"] is None
        await registry.landmarks(state, _packet(3))
        assert (await registry.vision(state, 3, _jpeg(), lambda *_: None))["stranger_frame_seq"] == 3
        faces[:] = [dict(faces[0], label="Unknown")]   # 30 Nov 2026: an unknown face counts as not the patient
        await registry.landmarks(state, _packet(4))
        result = await registry.vision(state, 4, _jpeg(), lambda *_: None)
        assert result["identity_status"] == "mismatch" and result["stranger_frame_seq"] == 4
        faces[:] = [dict(faces[0], box=[10, 10, 6, 6])]   # too small to judge: nothing
        await registry.landmarks(state, _packet(5))
        result = await registry.vision(state, 5, _jpeg(), lambda *_: None)
        assert result["identity_status"] == "mismatch" and result["stranger_frame_seq"] is None
    asyncio.run(scenario())


def test_robot_sessions_log_why_a_face_that_is_not_the_patient_counts_or_not(monkeypatch, caplog):
    """30 Nov 2026 diagnostic: for a robot session, a numbers-only line on the size and the face check's delay; never
    a name, and never for a browser session."""
    from app.services import monitor_service as service
    monkeypatch.setattr(service.IntakeDetectionService, "get_instance", classmethod(lambda cls: _Detector()))
    faces = [{"label": "Unknown", "distance": .5, "box": [10, 10, 40, 40]}]
    class Faces:
        def identify_faces(self, frame, choose):
            return {"faces": faces, "error": None, "boxes": [face["box"] for face in faces]}
    monkeypatch.setattr(service.FaceRecognitionService, "get_instance", classmethod(lambda cls: Faces()))

    async def scenario():
        registry = MonitorRegistry()
        robot = registry.start(7, 11, "Pearl", "Pearl", client_type="reachy")
        await registry.landmarks(robot, _packet(1))
        await registry.vision(robot, 1, _jpeg(), lambda *_: None)
        robot.stranger_logged_at = float("-inf")                       # past the once-a-second limit
        faces[:] = [dict(faces[0], box=[10, 10, 6, 6])]
        await registry.landmarks(robot, _packet(2))
        await registry.vision(robot, 2, _jpeg(), lambda *_: None)
        browser = registry.start(8, 12, "Pearl", "Pearl")
        await registry.landmarks(browser, _packet(1))
        await registry.vision(browser, 1, _jpeg(), lambda *_: None)

    with caplog.at_level("INFO", logger="app.services.monitor_service"):
        asyncio.run(scenario())
    lines = [record.getMessage() for record in caplog.records if "not the patient" in record.getMessage()]
    assert len(lines) == 2
    assert "40x40 px of 100x100 (floor 7x7)" in lines[0] and lines[0].endswith("counted=yes")
    assert "6x6 px" in lines[1] and lines[1].endswith("counted=no (too small)")
    assert "Unknown" not in " ".join(lines) and "Pearl" not in " ".join(lines)
