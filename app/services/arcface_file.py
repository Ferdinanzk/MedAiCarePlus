"""The ArcFace model file: which one is the right one, and getting it (models/face_recognition/arcface/SOURCE.md).

Its licence is for non-commercial research only, so it is neither in git nor in the public image GitHub builds. Two
programs get it from InsightFace's own release: scripts/fetch_face_model.py on a computer that builds its own image, and
a running server whose image has none (app/serve.py). Standard library only: the script runs without the app's packages.
"""

import hashlib
import os
import shutil
import urllib.request
import zipfile
from pathlib import Path

MODEL_SHA256 = "4c06341c33c2ca1f86781dab0e829f88ad5b64be9fba56e56bc9ebdefc619e43"
NAME = "w600k_r50.onnx"
URL = "https://github.com/deepinsight/insightface/releases/download/v0.7/buffalo_l.zip"   # 289 MB, the file is 174 MB
SILENCE_SECONDS = 60   # a connection that sends nothing for this long has failed; a slow one may take its time
CHUNK = 1 << 20


def check_file(path: Path) -> None:
    """Raises when the model file is missing or is not the pinned one: the server never runs another recogniser."""
    if not path.is_file():
        raise FileNotFoundError(f"the ArcFace model is missing at {path} (python scripts/fetch_face_model.py gets it)")
    with open(path, "rb") as handle:
        if hashlib.file_digest(handle, "sha256").hexdigest() != MODEL_SHA256:
            raise ValueError(f"the ArcFace model at {path} failed its integrity check")


def fetch(target: Path) -> None:
    """Download the release, take the one file out of it and check it. Only then it gets its name, so whatever goes wrong
    (it raises) there is never half a file or another file at target."""
    target.parent.mkdir(parents=True, exist_ok=True)
    # Always the same two names: what a killed download left behind is overwritten by the next one, never piled up
    package, part = target.with_suffix(".zip"), target.with_suffix(".part")
    try:
        with urllib.request.urlopen(URL, timeout=SILENCE_SECONDS) as answer, open(package, "wb") as out:
            shutil.copyfileobj(answer, out, CHUNK)
        with zipfile.ZipFile(package) as release, release.open(NAME) as content, open(part, "wb") as out:
            shutil.copyfileobj(content, out, CHUNK)
        check_file(part)
        os.replace(part, target)
    finally:
        package.unlink(missing_ok=True)
        part.unlink(missing_ok=True)
