"""Many people in view of the camera (19 Dec 2026). At the presentation of 18 Dec four faces in view were enough for
小慈 to look for nobody: three searches ended "patient absent" with the patient in front of her, in silence.

The real identify_faces runs here (only its three models are fakes), inside the real monitor session.
"""
import asyncio
import re
import threading
import time
import types
from pathlib import Path

import cv2
import numpy as np
import pytest

from tests.test_monitor_backend import _Emotion
from tests.test_monitor_modes import _Commits, _Detector

from app.services import crowd
from app.services import monitor_service as service
from app.services.face_recognition_service import CROWD_MAX_FACES, FaceRecognitionService
from app.services.monitor_service import MonitorRegistry

W, H = 480, 360   # the robot's frame
ok, _encoded = cv2.imencode(".jpg", np.zeros((H, W, 3), dtype=np.uint8))
JPEG = _encoded.tobytes()


class _Roi:
    def __init__(self, box):
        self.position, self.size = np.array(box[:2], dtype=float), np.array(box[2:], dtype=float)


class _Room:
    """Who stands in front of the camera: name -> pixel box. `matches`: name -> (gallery label, distance).
    `unreadable`: the faces the recogniser gives no descriptor for."""

    def __init__(self, people, matches=None, unreadable=()):
        self.people, self.unreadable = dict(people), set(unreadable)
        self.matches = {"pearl": ("pearl", 0.12), **(matches or {})}
        self.asked = []   # the names matched on each check: what a check costs
        self.rois = {}

    def service(self):
        room = self

        class Identifier:
            def clear(self):
                self.started = []

            def start_async(self, frame, rois, landmarks):
                assert len(landmarks) == len(rois)
                self.started = [room.rois[id(roi)] for roi in rois]
                room.asked.append(self.started)

            def postprocess(self):
                # ie_module.enqueue drops what is over the deployed requests
                return [types.SimpleNamespace(id=None, distance=1.0, descriptor=None) if name in room.unreadable else
                        types.SimpleNamespace(id=name, distance=room.matches.get(name, ("Unknown", 0.45))[1],
                                              descriptor=np.zeros(1))
                        for name in self.started[:CROWD_MAX_FACES]], []

            def get_identity_label(self, name):
                return room.matches.get(name, ("Unknown", 0.45))[0]

        def detect(inputs):
            found = {name: _Roi(box) for name, box in room.people.items()}
            room.rois = {id(roi): name for name, roi in found.items()}
            room.kept = list(found.values())   # keep them alive: their ids are the key
            return room.kept

        real = object.__new__(FaceRecognitionService)
        real.lock = threading.RLock()
        real.face_det = types.SimpleNamespace(infer=detect)
        real.lm_det = types.SimpleNamespace(infer=lambda inputs: [np.zeros((5, 2)) for _ in inputs[1]])
        real.face_id = Identifier()
        return real


def _group(count, patient_rank=None):
    """`count` people in rows of five, none overlapping, the biggest first (64 px wide down to 36); with
    `patient_rank` (0 = the biggest face) that one is the patient."""
    people = {}
    for i in range(count):
        width = 64 - 2 * i
        name = "pearl" if i == patient_rank else f"guest{i}"
        people[name] = [10 + (i % 5) * 94, 10 + (i // 5) * 118, width, width]
    return people


def _normal(box):
    return [box[0] / W, box[1] / H, box[2] / W, box[3] / H]


def _packet(seq, room, *, hands=(), timestamp=None, landmark_faces=None):
    """The landmark packet of this frame: MediaPipe follows 4 faces at most, here the patient and three others."""
    names = landmark_faces
    if names is None:
        names = (["pearl"] if "pearl" in room.people else []) + [n for n in room.people if n != "pearl"]
    faces, poses = [], []
    for name in names[:4]:
        x, y, w, h = _normal(room.people[name])
        faces.append({"box": [x, y, w, h], "points": [[x + w / 2, y + h / 2]] * 9})
        poses.append({"nose": [x + w / 2, y + h / 2], "shoulders": [[x, y + h * 1.4], [x + w, y + h * 1.4]],
                      "wrists": []})
    return {"frame_seq": seq, "timestamp": seq / 15 if timestamp is None else timestamp, "width": W, "height": H,
            "faces": faces, "poses": poses, "hands": list(hands)}


@pytest.fixture
def camera(monkeypatch):
    """camera(room): the models see this room from now on."""
    detector = _Detector()
    monkeypatch.setattr(FaceRecognitionService, "_available", True)
    monkeypatch.setattr(service.IntakeDetectionService, "get_instance", classmethod(lambda cls: detector))
    monkeypatch.setattr(service.EmotionService, "get_instance", classmethod(lambda cls: _Emotion()))

    def look_at(room):
        real = room.service()
        monkeypatch.setattr(service.FaceRecognitionService, "get_instance", classmethod(lambda cls: real))
        return room

    look_at.detector = detector
    return look_at


async def _check(registry, state, seq, room, commit=None, **packet):
    """One frame and its face check, as the robot's stream does twice a second."""
    await registry.landmarks(state, _packet(seq, room, **packet))
    state.verified_at -= 0.6 if state.verified() else 0.0   # half a second later: the next check is due
    return await registry.vision(state, seq, JPEG, commit)


SESSIONS = {"check-in": dict(mode="observe", client_type="reachy", checkin_search=True),
            "medicine search": dict(mode="observe", client_type="reachy"),
            "medicine watch": dict(mode="dose", client_type="reachy"),
            "web camera": dict(mode="dose", client_type="browser")}


def _start(kind, **more):
    options = {**SESSIONS[kind], **more}
    registry = MonitorRegistry()
    return registry, registry.start(7, 11 if options["mode"] == "dose" else None, "Pearl", "Pearl", **options)


# ── the patient among an audience ──

@pytest.mark.parametrize("kind", SESSIONS)
@pytest.mark.parametrize("count,rank", [(4, 0), (4, 3), (8, 0), (8, 7), (15, 0), (15, 6), (15, 14)])
def test_the_patient_is_found_and_kept_among_4_8_and_15_people(camera, kind, count, rank):
    """Whatever the size of their face in the crowd: found within 4 s of checks, then never lost again."""
    room = camera(_Room(_group(count, rank)))

    async def scenario():
        registry, state = _start(kind)
        seen = [(await _check(registry, state, seq, room))["identity_status"] for seq in range(1, 21)]
        assert "verified" in seen[:8], seen
        assert set(seen[seen.index("verified"):]) == {"verified"}, seen
        assert state.public()["target_box"] == pytest.approx(_normal(room.people["pearl"]))
    asyncio.run(scenario())


def test_a_check_matches_few_faces_however_many_are_in_view(camera):
    """About 80 ms a face with ArcFace: at most 5 a check until everybody near enough was looked at, then 3 as before;
    and never more than 3 when the audience sits too far to be recognised."""
    near, far = _group(15, 4), {"pearl": [200, 40, 90, 90]}
    far.update({f"guest{i}": [5 + 33 * i, 200, 24, 28] for i in range(14)})
    for people, most in ((near, 5), (far, 3)):
        room = camera(_Room(people))

        async def scenario():
            registry, state = _start("medicine search")
            for seq in range(1, 13):
                result = await _check(registry, state, seq, room)
            return result

        assert asyncio.run(scenario())["identity_status"] == "verified"
        costs = [len(names) for names in room.asked]
        assert max(costs) == most and costs[5:] == [3] * 7


def test_a_look_alike_deep_in_the_crowd_is_seen_before_anybody_is_called_the_patient(camera):
    """The second hit waits until everybody near enough was looked at: a search greets nobody either when two match."""
    room = camera(_Room(_group(10, 0), {"guest9": ("pearl", 0.28)}))

    async def scenario():
        registry, state = _start("medicine search")
        seen = {(await _check(registry, state, seq, room))["identity_status"] for seq in range(1, 13)}
        assert seen == {"verifying", "mismatch"}
    asyncio.run(scenario())


def test_up_to_three_faces_are_matched_as_before_however_small(camera):
    room = camera(_Room({"pearl": [10, 10, 20, 24], "guest0": [100, 10, 18, 20], "guest1": [200, 10, 90, 90]}))

    async def scenario():
        registry, state = _start("medicine search")
        await _check(registry, state, 1, room)
    asyncio.run(scenario())
    assert sorted(room.asked[0]) == ["guest0", "guest1", "pearl"]


def test_everybody_near_enough_is_looked_at_in_turn():
    boxes, room, now = list(_group(15).values()), crowd.Room(), 100.0

    def check(target=None):
        nonlocal now
        now += 0.5
        chosen = room.choose(boxes, 31.2)
        room.note(boxes, [boxes[i] for i in chosen], [boxes[target]] if target in chosen else [], 31.2, now)
        return chosen

    assert [check() for _ in range(3)] == [[0, 1, 2, 3, 4], [5, 6, 7, 8, 9], [10, 11, 12, 13, 14]]
    assert check(13) == [0, 1, 2, 3, 4]                         # nobody matched yet: round again
    while 13 not in check(13):
        pass
    followed = [check(13) for _ in range(7)]
    assert all(chosen[0] == 13 and len(chosen) == 3 for chosen in followed)   # the patient, and two others in turn
    assert {i for chosen in followed for i in chosen} == set(range(15))
    # A newcomer is looked at on the next check, and the check that credits a dose takes as many as it can.
    boxes.append([400, 300, 40, 40])
    assert 15 in room.choose(boxes, 31.2)[:2] and not room.doubled
    assert len(room.choose(boxes, 31.2, everyone=True)) == CROWD_MAX_FACES


def test_the_patient_is_found_also_when_the_people_around_them_keep_moving(camera):
    """Somebody who moved is somebody new to look at. They must not keep the patient from being found for ever."""
    async def scenario():
        registry, state = _start("medicine search")
        for seq in range(1, 9):
            moved = {"pearl": [10, 10, 64, 64],
                     **{f"guest{i}": [100 + (61 * i + 47 * seq) % 320, 85 * (i % 4) + 4 * seq, 40 + i, 40 + i]
                        for i in range(11)}}
            result = await _check(registry, state, seq, camera(_Room(moved)))
        assert result["identity_status"] == "verifying"
        state.room.alone_since -= crowd.ALONE_SECONDS
        assert (await _check(registry, state, 9, camera(_Room(moved))))["identity_status"] == "verified"
    asyncio.run(scenario())


def test_the_patient_absent_from_a_crowd_is_never_found(camera):
    room = camera(_Room(_group(15)))

    async def scenario():
        registry, state = _start("medicine search")
        for seq in range(1, 13):
            result = await _check(registry, state, seq, room)
            assert result["identity_status"] == "mismatch" and result["target_box"] is None
            assert state.identity_hits == 0
            # 小慈 asks the others to step back (the line itself waits for 3 s of this: the robot's rule).
            assert result["crowd_frame_seq"] == seq and result["stranger_frame_seq"] is None
    asyncio.run(scenario())


# ── two faces within the limit: nobody ──

@pytest.mark.parametrize("kind", SESSIONS)
def test_two_people_within_the_limit_are_nobody_however_much_closer_one_is(camera, kind):
    """A dose must never go to the wrong person: the closer match can be the look-alike (a turned head, back light)."""
    room = camera(_Room(_group(8, 2), {"guest0": ("pearl", 0.29)}))

    async def scenario():
        registry, state = _start(kind)
        for seq in range(1, 9):
            result = await _check(registry, state, seq, room)
            assert result["identity_status"] == "mismatch" and result["target_box"] is None
            assert result["crowd_frame_seq"] == seq
    asyncio.run(scenario())


def test_a_look_alike_is_never_the_patient_in_a_room_with_more_faces_than_one_check_can_match(camera):
    """The review of 19 Dec: eleven people near enough, the biggest face a look-alike, the patient the eleventh. The
    check that decides matched ten, never saw the patient, and credited the look-alike with the dose."""
    room = _Room(_group(11, 10), {"guest0": ("pearl", 0.2)})

    async def scenario():
        registry, state = _start("medicine watch")
        camera(room)
        for seq in range(1, 31):
            await registry.landmarks(state, _packet(seq, room))
        commits = _Commits()
        for seq in range(31, 51):
            state.candidate = _candidate(seq) if state.candidate is None else state.candidate
            result = await _check(registry, state, seq, room, commits)
            assert result["identity_status"] != "verified", seq
        assert commits.calls == [] and not result["candidate"]["ready"]
    asyncio.run(scenario())


async def _event(registry, state, seq, room, commits, hand=None):
    """A pill event on the next frame, then that frame's face check."""
    state.candidate = _candidate(seq + 1)
    return await _check(registry, state, seq + 1, room, commits, hands=[hand] if hand else ())


@pytest.mark.parametrize("widths", [(64, 60, 56, 30), (64, 60, 56, 30, 20, 18)])
def test_a_small_face_that_matches_too_stops_the_camera_from_recording(camera, widths):
    """The second review of 19 Dec: the patient's face was under the size a search looks at (30 of 31.2 px), so the
    check that credits the dose never matched it, called the look-alike alone, and recorded ('evt-wrong', 'auto')."""
    names = ["look-alike", "guest1", "guest2", "pearl", "guest4", "guest5"]
    room = _Room({name: [10 + 75 * i, 100, width, width] for i, (name, width) in enumerate(zip(names, widths))},
                 {"look-alike": ("pearl", 0.2)})

    async def scenario():
        registry, state = _start("medicine watch")
        camera(room)
        for seq in range(1, 31):
            await registry.landmarks(state, _packet(seq, room))
        for seq in range(31, 35):
            await _check(registry, state, seq, room)
        commits = _Commits()
        for seq in range(34, 40):
            result = await _event(registry, state, seq, room, commits)
        assert commits.calls == [] and result["identity_status"] == "mismatch" and not result["candidate"]["ready"]
    asyncio.run(scenario())


@pytest.mark.parametrize("why,others,unreadable", [
    ("ten small faces far behind: one frame's check cannot match all eleven", 10, ()),
    ("one face gave no descriptor", 2, ("guest1",)),
])
def test_anybody_not_matched_on_the_deciding_frame_means_family_is_asked(camera, why, others, unreadable):
    async def scenario(unreadable, others):
        registry, state = _start("medicine watch")
        people = {"pearl": [10, 10, 64, 64], **{f"guest{i}": [5 + 45 * i, 200, 20 - i, 20 - i] for i in range(others)}}
        seq = await _watched_dose(registry, state, camera(_Room({"pearl": people["pearl"]})))
        commits = _Commits()
        result = await _event(registry, state, seq, camera(_Room(people, unreadable=unreadable)), commits)
        return commits.calls, result["candidate"]

    commits, candidate = asyncio.run(scenario(unreadable, others))
    assert commits == [], why
    assert candidate["ready"] and candidate["decision"] == "uncertain" and candidate["hold_reason"] == "crowd"
    # Everybody matched, the small ones too: recorded as before.
    commits, _ = asyncio.run(scenario((), 9))
    assert commits == [("evt", "auto")]


def test_everybody_is_matched_once_and_only_when_the_mouth_is_clear(camera, monkeypatch):
    """The second review of 19 Dec: while the hand still covered the mouth every check matched all ten faces (about
    800 ms each with ArcFace), though such a frame can never release the event."""
    room = _Room(_group(10, 0))
    x, y, width, height = _normal(room.people["pearl"])
    covering = [[x + width / 2, y + height / 2]] * 13

    async def scenario(covered):
        registry, state = _start("medicine watch")
        seq = await _watched_dose(registry, state, camera(_Room({"pearl": room.people["pearl"]})))
        camera(room)
        for seq in range(seq + 1, seq + 6):
            await _check(registry, state, seq, room)
        room.asked.clear()
        commits = _Commits()
        state.candidate = _candidate(seq + 1)
        for seq in range(seq + 1, seq + 1 + covered):
            result = await _check(registry, state, seq, room, commits, hands=[covering])
            assert not result["candidate"]["ready"] and commits.calls == []
        assert all(len(names) <= 5 for names in room.asked) and len(room.asked) == covered
        return registry, state, seq, commits

    async def cleared():
        registry, state, seq, commits = await scenario(4)
        room.asked.clear()
        await _check(registry, state, seq + 1, room, commits)          # the hand is gone: everybody, once
        assert [len(names) for names in room.asked] == [10] and commits.calls == [("evt", "auto")]

    async def expired():
        registry, state, seq, commits = await scenario(4)
        state.candidate["created_at"] -= service.CANDIDATE_TIMEOUT_SECONDS
        result = await _check(registry, state, seq + 1, room, commits)
        assert result["candidate"] is None and commits.calls == []

    asyncio.run(cleared())
    asyncio.run(expired())


@pytest.mark.parametrize("matches,count,outcome", [
    ({"guest9": ("pearl", 0.28)}, 10, "nobody"),     # the tenth face matches too
    ({}, 10, "recorded"),
    ({}, 12, "family")])                              # more than one check can match
def test_people_who_walk_in_while_the_mouth_is_covered_are_looked_at_before_the_dose_is_credited(
        camera, matches, count, outcome):
    """The final review of 19 Dec: alone in view with the hand at the mouth the patient was proven alone, and on the
    next frame, the hand gone and ten people in view, that old proof was enough: nobody looked at them."""
    async def scenario():
        registry, state = _start("medicine watch")
        people = _group(count, 0)
        x, y, width, height = _normal(people["pearl"])
        covering = [[x + width / 2, y + height / 2]] * 13
        seq = await _watched_dose(registry, state, camera(_Room({"pearl": people["pearl"]})))
        alone = camera(_Room({"pearl": people["pearl"]}))
        commits = _Commits()
        result = await _event(registry, state, seq, alone, commits, hand=covering)
        assert not result["candidate"]["ready"] and alone.asked == [["pearl"]]
        room = camera(_Room(people, matches))
        result = await _check(registry, state, seq + 2, room, commits)
        assert [len(names) for names in room.asked] == [10]
        return commits.calls, result

    commits, result = asyncio.run(scenario())
    assert commits == ([("evt", "auto")] if outcome == "recorded" else [])
    if outcome == "nobody":
        assert result["identity_status"] == "mismatch" and not result["candidate"]["ready"]
    if outcome == "family":
        assert result["candidate"]["ready"] and result["candidate"]["hold_reason"] == "crowd"


def test_an_older_proof_never_releases_a_dose(camera, monkeypatch):
    """Also when the releasing frame was not known to be one beforehand, and so got the small check only."""
    async def scenario():
        registry, state = _start("medicine watch")
        people = _group(10, 0)
        alone = camera(_Room({"pearl": people["pearl"]}))
        seq = await _watched_dose(registry, state, alone)
        x, y, width, height = _normal(people["pearl"])
        commits = _Commits()
        await _event(registry, state, seq, alone, commits, hand=[[x + width / 2, y + height / 2]] * 13)
        with monkeypatch.context() as patch:
            patch.setattr(service, "_can_release", lambda state, packet: False)
            result = await _check(registry, state, seq + 2, camera(_Room(people)), commits)
        assert commits.calls == [] and not result["candidate"]["ready"]
        await _check(registry, state, seq + 3, camera(_Room(people)), commits)
        assert commits.calls == [("evt", "auto")]
    asyncio.run(scenario())


def test_the_patient_in_a_big_crowd_is_found_and_kept_and_family_is_asked_about_the_dose(camera):
    """Fourteen people stand near enough to be recognised: more than one check can match, so nobody can say on the
    event's own frame that no second face is the patient's. The visit goes on; the camera alone never records it."""
    async def scenario():
        registry, state = _start("medicine watch")
        seq = await _watched_dose(registry, state, camera(_Room({"pearl": [10, 10, 64, 64]})))
        room = camera(_Room(_group(14, 0)))
        commits = _Commits()
        for seq in range(seq + 1, seq + 11):
            assert (await _check(registry, state, seq, room, commits))["identity_status"] == "verified"
        state.candidate = _candidate(seq + 1)
        result = await _check(registry, state, seq + 1, room, commits)
        assert commits.calls == [] and result["identity_status"] == "verified"
        assert result["candidate"]["ready"] and result["candidate"]["decision"] == "uncertain"
        assert result["candidate"]["hold_reason"] == "crowd"
    asyncio.run(scenario())


@pytest.mark.parametrize("rival", [1, 9])
def test_two_matching_faces_stay_a_crowd_on_every_check_until_the_second_has_gone(camera, rival):
    """The review of 19 Dec: between two checks that saw both faces, one that saw the first only said "verifying",
    which reset the robot's 3 s, so the others were never asked to step back (0 of 20 checks), and every second check
    matched ten faces."""
    room = camera(_Room(_group(10, 0), {f"guest{rival}": ("pearl", 0.28)}))

    async def scenario():
        registry, state = _start("medicine search")
        seen = [await _check(registry, state, seq, room) for seq in range(1, 21)]
        first = next(i for i, result in enumerate(seen) if result["crowd_frame_seq"])
        assert first <= 3
        assert all(result["identity_status"] == "mismatch" and result["crowd_frame_seq"] for result in seen[first:])
        assert max(map(len, room.asked)) <= 5
        # The look-alike steps back: 3 s without a second match, then the patient is found.
        alone = camera(_Room({"pearl": room.people["pearl"]}))
        assert (await _check(registry, state, 21, alone))["identity_status"] == "mismatch"
        state.room.doubled_at -= crowd.DOUBLED_SECONDS
        for seq in (22, 23):
            result = await _check(registry, state, seq, alone)
        assert result["identity_status"] == "verified"
    asyncio.run(scenario())


def test_one_face_found_twice_is_not_two_people():
    """The detector can put a second box inside a big near face: no 3 s without a patient for that."""
    room = crowd.Room()
    room.note([[100, 60, 200, 200], [120, 80, 150, 150]], [[100, 60, 200, 200], [120, 80, 150, 150]],
              [[100, 60, 200, 200], [120, 80, 150, 150]], 31.2, 100.0)
    assert not room.doubled
    room.note([[10, 60, 90, 90], [300, 60, 90, 90]], [[10, 60, 90, 90], [300, 60, 90, 90]],
              [[10, 60, 90, 90], [300, 60, 90, 90]], 31.2, 100.5)
    assert room.doubled


def test_a_look_alike_who_turns_away_is_still_looked_at_first():
    """They moved a little and do not match for a moment: the next checks still compare both, so the 3 s without a
    second match mean something."""
    boxes, room = list(_group(12).values()), crowd.Room()
    room.note(boxes, boxes[:5], [boxes[0], boxes[4]], 31.2, 100.0)
    swayed = [[box[0] + 12, *box[1:]] for box in boxes]
    room.note(swayed, swayed[:5], [swayed[0]], 31.2, 100.5)
    assert room.doubled and room.choose(swayed, 31.2)[:2] == [0, 4]
    room.note(swayed, swayed[:5], [swayed[0]], 31.2, 100.0 + crowd.DOUBLED_SECONDS)
    assert not room.doubled and room.patient == [swayed[0]]


def test_a_patient_looking_down_beside_one_other_person_is_no_crowd(camera):
    """At home, taking the medicine with a relative beside them: their own face not matching for a moment must not
    bring "too many people"."""
    async def scenario():
        registry, state = _start("medicine watch")
        two = {"pearl": [10, 10, 64, 64], "guest0": [200, 10, 70, 70]}
        seq = await _watched_dose(registry, state, camera(_Room(two)))
        down = camera(_Room(two, {"pearl": ("Unknown", 0.41)}))
        for seq in range(seq + 1, seq + 9):
            result = await _check(registry, state, seq, down)
        assert result["identity_status"] == "mismatch"
        assert result["crowd_frame_seq"] is None and result["stranger_frame_seq"] is None
    asyncio.run(scenario())


def _candidate(seq):
    return {"event_id": "evt", "decision": "confirmed", "confidence": .9, "created_at": time.monotonic(),
            "frame_seq": seq, "emotion_probabilities": None, "identity_distance": .2, "ready": False}


async def _watched_dose(registry, state, room, upto=30):
    """Two seconds of a verified patient's dose session at 15 fps, alone in view."""
    for seq in range(1, upto + 1):
        await registry.landmarks(state, _packet(seq, room))
    for seq in (upto + 1, upto + 2):
        result = await _check(registry, state, seq, room)
    assert result["identity_status"] == "verified" and not result["degraded"]
    return upto + 2


def test_a_dose_is_recorded_only_when_nobody_else_big_enough_matches(camera):
    """The check that credits a dose looks at everyone: a look-alike who is only the 9th biggest face, and whom an
    ordinary check may not have reached yet, still stops the camera from recording it."""
    alone = _Room({"pearl": [10, 10, 64, 64]})

    async def scenario(matches):
        registry, state = _start("medicine watch")
        seq = await _watched_dose(registry, state, camera(alone))
        crowd_now = _group(10, 0)
        room = camera(_Room(crowd_now, matches))
        state.candidate = _candidate(seq + 1)
        commits = _Commits()
        result = await _check(registry, state, seq + 1, room, commits)
        return commits.calls, result, room

    commits, result, room = asyncio.run(scenario({"guest9": ("pearl", 0.28)}))
    assert commits == [] and result["identity_status"] == "mismatch" and not result["candidate"]["ready"]
    assert len(room.asked[0]) == 10
    commits, result, room = asyncio.run(scenario({}))
    assert commits == [("evt", "auto")] and result["identity_status"] == "verified"


# ── a crowd in the middle of a watched dose ──

def test_a_crowd_appearing_in_the_middle_of_a_watched_dose_changes_nothing_for_the_patient(camera):
    """Seven people, all with bigger faces than the patient's, walk in while the dose is watched: the session stays
    the patient's, follows the patient's face and hand, and the event is credited to the patient."""
    alone = _Room({"pearl": [200, 130, 50, 50]})
    others = {f"guest{i}": [5 + 118 * (i % 4), 5 if i < 4 else 240, 70, 80] for i in range(7)}

    async def scenario():
        registry, state = _start("medicine watch")
        seen = []
        original = camera.detector.process_frame

        async def process(u_id, session_id, payload, result_transform=None):
            seen.append(payload)
            return await original(u_id, session_id, payload, result_transform=result_transform)

        camera.detector.process_frame = process
        seq = await _watched_dose(registry, state, camera(alone))
        room = camera(_Room({**others, **alone.people}))
        commits = _Commits()
        x, y, w, h = _normal(room.people["pearl"])
        mouth = (x + w / 2, y + h / 2)
        hand, other_hand = [[x + w, y + h]] * 13, [[0.04, 0.3]] * 13
        for _ in range(6):
            seq += 1
            packet = _packet(seq, room, hands=[other_hand, hand])
            packet["poses"][0]["wrists"] = [[x + w, y + h, .9]]      # the patient's own wrist
            packet["poses"][1]["wrists"] = [[0.04, 0.3, .9]]         # a visitor's
            await registry.landmarks(state, packet)
            state.verified_at -= 0.6
            result = await registry.vision(state, seq, JPEG, commits)
            assert result["identity_status"] == "verified" and result["crowd_frame_seq"] is None
            assert result["target_box"] == pytest.approx([x, y, w, h])
            face, hands = seen[-1]["face_landmarks"], seen[-1]["hand_landmarks"]
            assert (face[13]["x"], face[13]["y"]) == pytest.approx(mouth)
            assert len(hands) == 1 and (hands[0][0]["x"], hands[0][0]["y"]) == pytest.approx((x + w, y + h))
        camera.detector.script = {seq + 1: ("confirmed", "evt-dose")}
        await _check(registry, state, seq + 1, room, commits)
        assert commits.calls == [("evt-dose", "auto")]
    asyncio.run(scenario())


def test_an_event_whose_face_was_not_the_one_matched_after_it_goes_to_family(camera):
    """The event happened at one face and the patient is then matched at another, other people in view: whose mouth it
    was is not proven, so the camera never records the dose itself. Alone in view it was the patient who moved."""
    async def scenario(others):
        registry, state = _start("medicine watch")
        seq = await _watched_dose(registry, state, camera(_Room({"pearl": [20, 20, 64, 64]})))
        state.candidate = _candidate(seq)
        commits = _Commits()
        moved = camera(_Room({"pearl": [300, 20, 64, 64], **others}))
        for step in (1, 2):
            result = await _check(registry, state, seq + step, moved, commits)
        assert result["identity_status"] == "verified"
        return commits.calls, result

    commits, result = asyncio.run(scenario({"guest0": [20, 20, 64, 64]}))
    assert commits == []
    assert result["candidate"]["ready"] and result["candidate"]["decision"] == "uncertain"
    assert result["candidate"]["hold_reason"] == "face_moved"
    commits, _ = asyncio.run(scenario({}))
    assert commits == [("evt", "auto")]


# ── when 小慈 asks the others to step back ──

@pytest.mark.parametrize("people,matches,line", [
    ({"guest0": [10, 10, 60, 60]}, {}, "stranger"),                                    # one person: 「您不是…」 as before
    ({"guest0": [10, 10, 60, 60], "far": [200, 10, 20, 24]}, {}, "stranger"),          # ... whoever sits far behind
    ({"guest0": [10, 10, 60, 60], "guest1": [200, 10, 50, 50]}, {}, "crowd"),
    ({"far0": [10, 10, 20, 24], "far1": [200, 10, 20, 24], "far2": [300, 10, 20, 24]}, {}, None),
    ({"pearl": [10, 10, 60, 60], "guest0": [200, 10, 60, 60], "guest1": [300, 10, 60, 60]}, {}, None),   # found
    ({"pearl": [10, 10, 60, 60], "guest0": [200, 10, 60, 60]}, {"guest0": ("pearl", .2)}, "crowd"),
    ({}, {}, None),
])
def test_the_server_says_which_line_a_check_asks_for(camera, people, matches, line):
    room = camera(_Room(people, matches))

    async def scenario():
        registry, state = _start("medicine search")
        result = await _check(registry, state, 1, room)
        assert (result["stranger_frame_seq"], result["crowd_frame_seq"]) == (
            1 if line == "stranger" else None, 1 if line == "crowd" else None)
        state.stranger_at -= 2          # old news
        assert state.public()["crowd_frame_seq"] is None and state.public()["stranger_frame_seq"] is None
    asyncio.run(scenario())


def test_a_face_that_could_not_be_read_is_still_somebody_in_view(camera):
    """The patient's own face gave no descriptor (ArcFace: its points gave no placement): the one other person is not
    told to fetch the patient, who stands beside them."""
    room = camera(_Room({"pearl": [10, 10, 60, 60], "guest0": [200, 10, 60, 60]}, unreadable={"pearl"}))

    async def scenario():
        registry, state = _start("medicine search")
        result = await _check(registry, state, 1, room)
        assert result["stranger_frame_seq"] is None and result["crowd_frame_seq"] is None
        assert result["identity_status"] == "mismatch"
    asyncio.run(scenario())


def test_four_other_faces_in_the_landmark_models_places_are_a_crowd(camera):
    """MediaPipe follows 4 faces at most. When all four are other people's, the matched patient cannot be watched:
    not a hit, and the others are asked to step back."""
    room = camera(_Room(_group(6, 0)))

    async def scenario():
        registry, state = _start("medicine watch")
        for seq in (1, 2, 3):
            await registry.landmarks(state, _packet(seq, room, landmark_faces=[f"guest{i}" for i in range(1, 5)]))
            result = await registry.vision(state, seq, JPEG, None)
            assert result["identity_status"] == "mismatch" and result["target_box"] is None
            assert result["crowd_frame_seq"] == seq
        for seq in (4, 5):
            result = await _check(registry, state, seq, room)
        assert result["identity_status"] == "verified"
    asyncio.run(scenario())


def test_choosing_among_many_faces_has_one_owner():
    """No switch and no second face limit: only crowd.Room says which faces are matched, only the monitor asks it."""
    app = Path(__file__).resolve().parents[1] / "app"
    users, old = set(), []
    for path in app.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        if re.search(r"room\.(choose|note)\(|room\.choose,|crowd\.Room\(|near_faces\(", text):
            users.add(path.name)
        if re.search(r"ROBOT_CROWD_MATCH|[\"']saturated[\"']|len\((rois|faces|boxes)\) >= 4", text):
            old.append(path.name)
    assert users == {"crowd.py", "monitor_service.py"} and not old
