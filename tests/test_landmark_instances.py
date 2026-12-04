"""Per-person landmark runs in parallel (16 Nov 2026, services/landmarks/engine.py Tracker `instances`, from
C:\\pilldetector\\harness\\live_server.py): the runs for the faces / hands / bodies a tracker already follows go out to
their own executor while the detector runs; a newly detected one runs afterwards in the step itself. The results are
read in the same order, so a frame's landmarks are the same as one after another. LandmarkService loads the models
on one ONNX Runtime thread and gives every engine a pool of its own for these runs."""

import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import numpy as np
import pytest

from app.services import landmark_service
from app.services.landmarks import engine
from app.services.landmarks import geometry as geo


def _roi(x: float) -> geo.Roi:
    return geo.Roi(x, 50.0, 20.0, 20.0, 0.0)


def _tracker(rois, detected=(), instances=None, presence=None, detect_every=1):
    """A Tracker without models: landmarks() gives each roi a point at its centre (and records the thread it ran
    on), detect() gives `detected`; roi_from_landmarks centres the next roi on that point."""
    tracker = object.__new__(engine.Tracker)
    tracker.spec = SimpleNamespace(max_instances=4, cheap_detector=False,
                                   roi_from_landmarks=lambda points: _roi(float(points[0][0])))
    tracker.detect_every, tracker.run_every, tracker.instances = detect_every, 1, instances
    tracker.rois, tracker.last, tracker.frames = list(rois), [], 0
    tracker.ran_on = {}
    presence = presence or {}

    def landmarks(image, roi):
        tracker.ran_on[roi.x] = threading.current_thread().name
        return presence.get(roi.x, 1.0), np.array([[roi.x, 50.0, 0.0]], dtype=np.float32)

    tracker.landmarks = landmarks
    tracker.detect = lambda image: list(detected)
    return tracker


def _xs(found):
    return [float(points[0][0]) for points in found]


@pytest.fixture
def pool():
    executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="instances-test")
    yield executor
    executor.shutdown(wait=True)


def test_parallel_runs_give_the_same_landmarks_in_the_same_order(pool):
    rois, new = [_roi(10.0), _roi(100.0), _roi(200.0)], [_roi(300.0)]
    serial, parallel = _tracker(rois, new), _tracker(rois, new, instances=pool)
    assert _xs(parallel.step(None)) == _xs(serial.step(None)) == [10.0, 100.0, 200.0, 300.0]
    assert [r.x for r in parallel.rois] == [r.x for r in serial.rois]


def test_the_followed_ones_run_on_the_pool_and_a_new_detection_in_the_step(pool):
    tracker = _tracker([_roi(10.0), _roi(100.0)], [_roi(300.0)], instances=pool)
    tracker.step(None)
    assert tracker.ran_on[10.0].startswith("instances-test") and tracker.ran_on[100.0].startswith("instances-test")
    assert tracker.ran_on[300.0] == threading.current_thread().name


def test_without_a_pool_every_run_is_in_the_step():
    tracker = _tracker([_roi(10.0), _roi(100.0)])
    tracker.step(None)
    assert set(tracker.ran_on.values()) == {threading.current_thread().name}


def test_a_lost_instance_is_dropped_as_before(pool):
    rois = [_roi(10.0), _roi(100.0), _roi(200.0)]
    serial = _tracker(rois, presence={100.0: 0.1}, detect_every=99)
    parallel = _tracker(rois, presence={100.0: 0.1}, detect_every=99, instances=pool)
    serial.frames = parallel.frames = 1      # no detection due on this frame
    assert _xs(parallel.step(None)) == _xs(serial.step(None)) == [10.0, 200.0]


def test_a_failed_run_raises_from_the_step(pool):
    tracker = _tracker([_roi(10.0)], instances=pool)

    def broken(image, roi):
        raise RuntimeError("model failed")

    tracker.landmarks = broken
    with pytest.raises(RuntimeError, match="model failed"):
        tracker.step(None)


def test_the_engine_hands_its_trackers_the_instances_pool(pool):
    models = {}
    for spec in engine.SPECS.values():
        models[spec.detector_file] = SimpleNamespace(output_named_by_size=lambda size: "out")
        models[spec.landmark_file] = SimpleNamespace(output_named_by_size=lambda size: "out")
    with ThreadPoolExecutor(max_workers=3) as executor:
        vision = engine.VisionEngine(models, executor, instances=pool)
        assert {tracker.instances for tracker in vision.trackers.values()} == {pool}
        assert all(tracker.instances is None for tracker in engine.VisionEngine(models, executor).trackers.values())


def test_the_service_loads_one_thread_models_and_a_separate_instances_pool(monkeypatch, tmp_path):
    for name in landmark_service.MODEL_SHA256:
        (tmp_path / name).write_bytes(b"x")
    monkeypatch.setattr(landmark_service, "_sha256", lambda path: landmark_service.MODEL_SHA256[path.name])
    loaded = {}
    monkeypatch.setattr(landmark_service, "load_models",
                        lambda models_dir, threads: loaded.setdefault("threads", threads) and {})
    made = {}
    monkeypatch.setattr(landmark_service, "VisionEngine", lambda models, executor, **kw: made.update(kw, executor=executor))
    monkeypatch.setattr(landmark_service.LandmarkService, "_available", False)
    service = landmark_service.LandmarkService(tmp_path, depth_path=None, objects_path=None)
    try:
        assert loaded["threads"] == 1
        service.new_engine()
        assert made["instances"] is service.instances
        assert made["executor"] is service.executor and service.instances is not service.executor
    finally:
        service.executor.shutdown(wait=False)
        service.instances.shutdown(wait=False)
