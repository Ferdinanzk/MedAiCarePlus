"""A server whose image has no ArcFace file gets the file itself (app/services/arcface_file.py, app/serve.py): the
public image GitHub builds must not contain it. Nothing here touches the network: the release is a small zip on disk."""

import asyncio
import hashlib
import os
import re
import subprocess
import sys
import types
import urllib.error
import zipfile
from pathlib import Path

import pytest

from app import config, startup_report
from app.services import arcface_file

REPO = Path(__file__).resolve().parent.parent
MODEL = b"the model" * 1000


@pytest.fixture
def release(tmp_path, monkeypatch):
    """InsightFace's zip, with the pinned file and another one in it."""
    package = tmp_path / "buffalo_l.zip"
    with zipfile.ZipFile(package, "w", zipfile.ZIP_DEFLATED) as out:
        out.writestr("det_10g.onnx", b"something else")
        out.writestr(arcface_file.NAME, MODEL)
    monkeypatch.setattr(arcface_file, "URL", package.as_uri())
    monkeypatch.setattr(arcface_file, "MODEL_SHA256", hashlib.sha256(MODEL).hexdigest())
    return package


def _left(target):
    return sorted(path.name for path in target.parent.iterdir())


def test_the_one_file_is_taken_out_and_nothing_else_stays(release, tmp_path):
    target = tmp_path / "volume" / "arcface" / arcface_file.NAME
    target.parent.mkdir(parents=True)
    target.with_suffix(".zip").write_bytes(b"what a killed download left")
    arcface_file.fetch(target)
    assert target.read_bytes() == MODEL and _left(target) == [arcface_file.NAME]


@pytest.mark.parametrize("broken", ["another file", "cut off", "not a zip"])
def test_a_wrong_or_broken_download_never_becomes_the_model(release, tmp_path, monkeypatch, broken):
    if broken == "another file":
        monkeypatch.setattr(arcface_file, "MODEL_SHA256", "0" * 64)
    else:
        release.write_bytes(release.read_bytes()[:-40] if broken == "cut off" else b"<html>come back later</html>")
    target = tmp_path / "volume" / arcface_file.NAME
    with pytest.raises((ValueError, zipfile.BadZipFile)):
        arcface_file.fetch(target)
    assert _left(target) == []


# --- the running server (app/serve.py) ---

@pytest.fixture
def serve(monkeypatch, tmp_path):
    from app import serve
    calls = []

    async def note(name):
        calls.append(name)

    service = types.SimpleNamespace(load=lambda: calls.append("load"))
    monkeypatch.setattr(serve, "FaceRecognitionService",
                        types.SimpleNamespace(_available=False, get_instance=lambda: service))
    monkeypatch.setattr(serve, "start_faces", lambda: note("faces"))
    monkeypatch.setattr(serve, "mark_models", lambda: note("models"))
    monkeypatch.setattr(config, "ARCFACE_MODEL_PATH", tmp_path / "volume" / arcface_file.NAME)
    monkeypatch.setattr(startup_report, "_report", {})
    return types.SimpleNamespace(module=serve, calls=calls)


def test_a_missing_model_is_fetched_again_and_again_and_then_used_without_a_restart(serve, monkeypatch):
    waits, said = [], []

    def fetch(target):
        assert target == config.ARCFACE_MODEL_PATH
        serve.calls.append("fetch")
        if serve.calls.count("fetch") < 9:
            raise urllib.error.URLError("no route to host")

    async def sleep(seconds):   # what GET /health says meanwhile
        waits.append(seconds)
        said.append(startup_report.summary())

    monkeypatch.setattr(arcface_file, "fetch", fetch)
    monkeypatch.setattr(serve.module.asyncio, "sleep", sleep)
    asyncio.run(serve.module.get_face_model())
    assert serve.calls == ["fetch"] * 9 + ["load", "faces", "models"]
    assert waits == [60, 120, 240, 480, 960, 1920, 3600, 3600]
    assert said[0]["degraded"] == said[0]["pending"] == ["faces"]
    detail = said[0]["stages"]["faces"]["detail"]
    assert "no route to host" in detail and "nobody is recognised" in detail and "next try in 1 min" in detail


@pytest.mark.parametrize("there", ["loaded", "on disk"])
def test_where_the_file_is_there_nothing_is_downloaded(serve, monkeypatch, there):
    """The laptop. A file that is there but is not the right one is not replaced either: check_file says so."""
    if there == "loaded":
        monkeypatch.setattr(serve.module.FaceRecognitionService, "_available", True)
    else:
        config.ARCFACE_MODEL_PATH.parent.mkdir()
        config.ARCFACE_MODEL_PATH.write_bytes(b"x")
    monkeypatch.setattr(arcface_file, "fetch", lambda target: pytest.fail("a download"))
    asyncio.run(serve.module.get_face_model())
    assert serve.calls == [] and startup_report.summary()["stages"] == {}


def test_only_the_server_program_itself_downloads():
    """Tests, tools and scripts/install.sh never run app/serve.py, so they can never start a download."""
    users = [path.relative_to(REPO).as_posix() for folder in ("app", "scripts") for path in (REPO / folder).rglob("*.py")
             if re.search(r"arcface_file\.fetch\(|arcface_file\.fetch,|import fetch", path.read_text(encoding="utf-8"))]
    assert users == ["app/serve.py", "scripts/fetch_face_model.py"]
    source = (REPO / "app/serve.py").read_text(encoding="utf-8")
    assert source.count("get_face_model()") == 2   # its definition, and main(), which only `python -m app.serve` runs
    assert "fetch_face_model" not in (REPO / "scripts/install.sh").read_text(encoding="utf-8")


def test_the_service_recognises_people_once_the_file_has_come(monkeypatch, tmp_path):
    pytest.importorskip("openvino")
    from app.services import face_recognition_service as frs

    class Recogniser:
        def __init__(self, core, path, device, match_threshold):
            arcface_file.check_file(path)

        def set_faces_database(self, database):
            self.faces_database = database

    path = tmp_path / arcface_file.NAME
    monkeypatch.setattr(arcface_file, "MODEL_SHA256", hashlib.sha256(MODEL).hexdigest())
    monkeypatch.setattr(frs, "ArcFace", Recogniser)
    monkeypatch.setattr(frs, "ARCFACE_MODEL_PATH", path)
    for name in ("_available", "problem"):
        monkeypatch.setattr(frs.FaceRecognitionService, name, getattr(frs.FaceRecognitionService, name))
    service = frs.FaceRecognitionService()
    assert not service._available and "missing" in service.problem
    path.write_bytes(MODEL)
    service.load()
    assert service._available and service.problem is None and len(service.face_id.faces_database) == 0


@pytest.mark.parametrize("in_image", [True, False])
def test_the_file_is_looked_for_in_the_image_and_else_on_the_clips_volume(tmp_path, in_image):
    """Two existing mounts of docker-compose.yml decide it: that file is not updated on the shared server."""
    image, volume = tmp_path / "image", tmp_path / "volume"
    if in_image:
        (image / "arcface").mkdir(parents=True)
        (image / "arcface" / arcface_file.NAME).write_bytes(b"x")
    env = {**os.environ, "FACE_REC_BASE": str(image), "MED_CLIP_DIR": str(volume), "PYTHONPATH": str(REPO)}
    env.pop("ARCFACE_MODEL_PATH", None)
    found = subprocess.run([sys.executable, "-c", "from app import config; print(config.ARCFACE_MODEL_PATH)"], env=env,
                           cwd=REPO, capture_output=True, text=True, check=True).stdout.strip()
    assert Path(found) == (image if in_image else volume) / "arcface" / arcface_file.NAME
    assert "medclips:/var/medcare/clips" in (REPO / "docker-compose.yml").read_text(encoding="utf-8")
