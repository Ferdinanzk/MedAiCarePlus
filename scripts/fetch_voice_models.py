"""Download the speech models the server uses to hear 小慈's name, side talk and the patient's voice emotion.

They are not in git. Run once after cloning, before `docker compose up -d --build`:  python scripts/fetch_voice_models.py
Without them the server starts, but the name does not wake 小慈 and the voice emotion is off. About 200 MB. Sources and
licences: models/attention/SOURCE.md, models/voice_emotion/README.md. Every file is checked against the SHA-256 the app pins.
"""

import ast
import hashlib
import io
import tarfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RELEASES = "https://github.com/k2-fsa/sherpa-onnx/releases/download"
KWS = "sherpa-onnx-kws-zipformer-zh-en-3M-2025-12-20"
SENSE = "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17"
# address: {the name inside the archive (None: the download is the file): where it goes under models/}
SOURCES = {
    f"{RELEASES}/kws-models/{KWS}.tar.bz2": {
        f"{KWS}/encoder-epoch-13-avg-2-chunk-16-left-64.int8.onnx": "attention/kws/encoder.int8.onnx",
        f"{KWS}/decoder-epoch-13-avg-2-chunk-16-left-64.onnx": "attention/kws/decoder.onnx",
        f"{KWS}/joiner-epoch-13-avg-2-chunk-16-left-64.int8.onnx": "attention/kws/joiner.int8.onnx",
        f"{KWS}/tokens.txt": "attention/kws/tokens.txt",
    },
    f"{RELEASES}/asr-models/{SENSE}.tar.bz2": {
        f"{SENSE}/model.int8.onnx": "attention/sensevoice/model.int8.onnx",
        f"{SENSE}/tokens.txt": "attention/sensevoice/tokens.txt",
    },
    f"{RELEASES}/asr-models/silero_vad.onnx": {None: "attention/vad/silero_vad.onnx"},
    "https://huggingface.co/pearlyjam21/multimodal-emotion-zh/resolve/dfe501171a3f64f548e5942cd16eeb00385d2973/"
    "speech/ser_ecapa_v3.onnx": {None: "voice_emotion/ser_ecapa_v3.onnx"},
}


def pinned(source: str):
    """MODEL_SHA256 as the app's own code says it (read, not imported: the app's packages are not needed here)."""
    for node in ast.parse((ROOT / "app/services" / source).read_text("utf-8")).body:
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", None) == "MODEL_SHA256":
            return ast.literal_eval(node.value)
    raise SystemExit(f"app/services/{source} pins no MODEL_SHA256")


EXPECTED = {f"attention/{name}": digest for name, digest in pinned("side_talk.py").items()}
EXPECTED["voice_emotion/ser_ecapa_v3.onnx"] = pinned("voice_emotion.py")


def good(data: bytes, name: str) -> bool:
    return hashlib.sha256(data).hexdigest() == EXPECTED[name]


for url, files in SOURCES.items():
    missing = {inside: name for inside, name in files.items()
               if not (path := ROOT / "models" / name).exists() or not good(path.read_bytes(), name)}
    for name in files.values():
        if name not in missing.values():
            print(f"ok        {name}")
    if not missing:
        continue
    print(f"download  {url}")
    data = urllib.request.urlopen(url, timeout=120).read()
    archive = None if None in missing else tarfile.open(fileobj=io.BytesIO(data), mode="r:bz2")
    for inside, name in missing.items():
        content = data if archive is None else archive.extractfile(inside).read()
        if not good(content, name):
            raise SystemExit(f"{name}: checksum mismatch; not saved")
        path = ROOT / "models" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        print(f"fetched   {name} ({len(content) // 1024} KB)")
