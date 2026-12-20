"""ArcFace, the server's one face recogniser (19 Dec 2026): how a face is cut out, matched, and what a missing or wrong
model file does. The comparison with the reference (tests of 9 Dec 2026, arcface_compare.py) needs the model file, which
is not in git: it is skipped without it."""

import logging
import os
import re
import types
from pathlib import Path

import numpy as np
import pytest

from app import config
from app.services import arcface, face_recognition_service as frs
from app.services.arcface import REFERENCE_POINTS, VECTOR_SIZE, ArcFace, face_input
from app.services.face_recognition_service import FaceRecognitionService

REPO = Path(__file__).resolve().parent.parent
# A face's points in a 640x480 frame: ArcFace's own places, turned, 1.5 times as big and moved
TURN = np.deg2rad(20)
POINTS = (REFERENCE_POINTS - 56) @ (1.5 * np.array([[np.cos(TURN), np.sin(TURN)], [-np.sin(TURN), np.cos(TURN)]])) + [400, 200]


def _roi(x, y, w, h):
    return types.SimpleNamespace(position=np.array([x, y], float), size=np.array([w, h], float))


def test_the_source_file_names_the_pinned_model_and_its_licence():
    source = (REPO / "models/face_recognition/arcface/SOURCE.md").read_text(encoding="utf-8")
    assert arcface.MODEL_SHA256 in source
    assert "non-commercial" in source


def test_there_is_one_face_recogniser():
    """One place computes a face's numbers. The previous model is gone from the repo, so nothing can fall back to it."""
    assert not list((REPO / "models/face_recognition").rglob("*reidentification*"))
    assert not (REPO / "models/face_recognition/face_identifier.py").exists()
    made = [path.relative_to(REPO).as_posix() for folder in ("app", "models") for path in (REPO / folder).rglob("*.py")
            if re.search(r"\bArcFace\(|FaceIdentifier", path.read_text(encoding="utf-8"))]
    assert made == ["app/services/face_recognition_service.py"]


@pytest.mark.parametrize("content, reason", [(None, "missing"), (b"another model", "integrity")])
def test_without_the_right_model_file_nobody_is_recognised_and_it_is_loud(monkeypatch, tmp_path, caplog, content, reason):
    pytest.importorskip("openvino")
    path = tmp_path / "w600k_r50.onnx"
    if content is not None:
        path.write_bytes(content)
    monkeypatch.setattr(frs, "ARCFACE_MODEL_PATH", path)
    for name in ("_available", "problem"):
        monkeypatch.setattr(FaceRecognitionService, name, getattr(FaceRecognitionService, name))
    with caplog.at_level(logging.ERROR):
        service = FaceRecognitionService()
    assert FaceRecognitionService._available is False and reason in FaceRecognitionService.problem
    assert [r.levelname for r in caplog.records] == ["ERROR"] and "NOT AVAILABLE" in caplog.text
    assert service.identify_faces(np.zeros((10, 10, 3), np.uint8), lambda boxes: [])["error"]
    from app import startup_report
    ok, detail = startup_report.faces(FaceRecognitionService, [])
    assert not ok and reason in detail and "nobody is recognised" in detail


def test_the_face_is_cut_out_of_the_full_frame_at_arcfaces_places():
    frame = np.zeros((480, 640, 3), np.uint8)
    for x, y in POINTS:   # a white dot on each point
        frame[int(round(y)) - 2:int(round(y)) + 3, int(round(x)) - 2:int(round(x)) + 3] = 255
    blob = face_input(frame, POINTS)
    assert blob.shape == (1, 3, 112, 112) and blob.dtype == np.float32
    for x, y in REFERENCE_POINTS:
        around = blob[0, 0, int(y) - 3:int(y) + 4, int(x) - 3:int(x) + 4]
        assert around.max() > 0.9
    assert blob.min() == -1.0   # (0 - 127.5) / 127.5


def test_the_picture_is_rgb():
    frame = np.zeros((480, 640, 3), np.uint8)
    frame[:, :, 0] = 255   # blue, as OpenCV holds it
    blob = face_input(frame, POINTS)
    assert np.allclose(blob[0, 2], 1.0) and np.allclose(blob[0, 0], -1.0)


def test_points_that_place_no_face_give_no_input():
    assert face_input(np.zeros((480, 640, 3), np.uint8), np.full((5, 2), 100.0)) is None


# --- postprocess: FacesDatabase's matching with given numbers ---

class _Gallery:
    def __init__(self, distances):
        self.distances = distances
        self.asked = None

    def __len__(self):
        return len(self.distances)

    def __getitem__(self, index):
        return types.SimpleNamespace(label=f"p{index}")

    def match_faces(self, descriptors, algo):
        assert algo == "MIN_DIST"
        self.asked = descriptors
        return [(int(np.argmin(self.distances)), min(self.distances))] * len(descriptors)


def _face_id(descriptors, gallery, threshold=0.3):
    face_id = object.__new__(ArcFace)
    face_id.get_descriptors = lambda: descriptors
    face_id.faces_database, face_id.match_threshold, face_id.match_algo = gallery, threshold, "MIN_DIST"
    return face_id


@pytest.mark.parametrize("distance, label", [(0.3, "p1"), (0.3001, "Unknown")])
def test_the_limit_itself_is_a_match(distance, label):
    face_id = _face_id([np.ones(VECTOR_SIZE)], _Gallery([0.9, distance]))
    (result,), unknown = face_id.postprocess()
    assert face_id.get_identity_label(result.id) == label and result.distance == distance
    assert unknown == ([] if label != "Unknown" else [0])


def test_a_face_without_numbers_is_unknown_and_the_others_keep_their_places():
    vector = np.ones(VECTOR_SIZE)
    face_id = _face_id([None, vector], _Gallery([0.1]))
    results, unknown = face_id.postprocess()
    assert [face_id.get_identity_label(r.id) for r in results] == ["Unknown", "p0"]
    assert unknown == [0] and results[0].distance == arcface.NO_MATCH and face_id.faces_database.asked == [vector]


@pytest.mark.parametrize("gallery", [None, _Gallery([])])
def test_an_empty_gallery_makes_every_face_unknown(gallery):
    results, unknown = _face_id([np.ones(VECTOR_SIZE)] * 2, gallery).postprocess()
    assert [r.id for r in results] == [ArcFace.UNKNOWN_ID] * 2 and unknown == [0, 1]


# --- the real model ---

def _need_the_model():
    """Skipped without the file, but never when the run names where it is (scripts/install.sh does)."""
    if not config.ARCFACE_MODEL_PATH.is_file():
        if os.getenv("ARCFACE_MODEL_PATH"):
            pytest.fail(f"no ArcFace model at {config.ARCFACE_MODEL_PATH}")
        pytest.skip("the ArcFace model is not here (python scripts/fetch_face_model.py)")


@pytest.mark.parametrize("named, outcome", [(True, pytest.fail.Exception), (False, pytest.skip.Exception)])
def test_an_install_never_skips_the_real_model(monkeypatch, tmp_path, named, outcome):
    monkeypatch.setattr(config, "ARCFACE_MODEL_PATH", tmp_path / "w600k_r50.onnx")
    monkeypatch.setenv("ARCFACE_MODEL_PATH", "/models/w600k_r50.onnx") if named else monkeypatch.delenv(
        "ARCFACE_MODEL_PATH", raising=False)
    with pytest.raises(outcome):
        _need_the_model()


def test_the_installer_tests_the_image_it_builds_on():
    """`latest` is the version being replaced: its packages and models say nothing about the new one."""
    script = (REPO / "scripts/install.sh").read_text(encoding="utf-8")
    tests = script[script.index("server_tests() {"):script.index("busy_server() {")]
    assert "medcareai2-app:base" in tests and "latest" not in tests and "-e ARCFACE_MODEL_PATH=" in tests
    assert "TEST_IMAGE=medcareai2-app:base whole_flow" in script
    assert '"${TEST_IMAGE:-medcareai2-app:latest}"' in (REPO / "scripts/whole-flow-test.sh").read_text(encoding="utf-8")


def test_the_server_computes_the_numbers_of_the_tested_reference():
    """As arcface_compare.py (the test of 9 Dec 2026, ONNX Runtime) computes them, also for a whole crowd at once and for a
    face whose points place nothing among them, each in its own place."""
    _need_the_model()
    cv2 = pytest.importorskip("cv2")
    ort = pytest.importorskip("onnxruntime")
    from openvino import Core
    rng = np.random.default_rng(4)
    frame = cv2.resize(rng.integers(0, 256, (30, 40, 3), np.uint8), (640, 480), interpolation=cv2.INTER_CUBIC)
    rois = [_roi(*rng.uniform((0, 0, 60, 80), (400, 300, 200, 180))) for _ in range(frs.CROWD_MAX_FACES)]
    landmarks = [REFERENCE_POINTS / 112 + rng.uniform(-0.04, 0.04, (5, 2)) for _ in rois]

    face_id = ArcFace(Core(), config.ARCFACE_MODEL_PATH, "CPU", match_threshold=0.3)
    face_id.start_async(frame, [rois[0]] + rois, [np.full((5, 2), 0.5)] + landmarks)
    none, *mine = face_id.get_descriptors()
    assert none is None
    face_id.clear()
    assert face_id.get_descriptors() == []

    session = ort.InferenceSession(str(config.ARCFACE_MODEL_PATH), providers=["CPUExecutionProvider"])
    for roi, points, vector in zip(rois, landmarks, mine, strict=True):
        pixels = (points * roi.size + roi.position).astype(np.float32)
        matrix, _ = cv2.estimateAffinePartial2D(pixels, REFERENCE_POINTS, method=cv2.LMEDS)
        face = cv2.warpAffine(frame, matrix, (112, 112), borderValue=0.0)[:, :, ::-1]
        blob = ((face.astype(np.float32) - 127.5) / 127.5).transpose(2, 0, 1)[np.newaxis]
        reference = session.run(None, {session.get_inputs()[0].name: blob})[0][0]
        assert vector.shape == (VECTOR_SIZE,) and vector.dtype == np.float32
        cosine = vector @ reference / np.linalg.norm(vector) / np.linalg.norm(reference)
        assert cosine > 0.99999
