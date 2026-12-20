"""Download the ArcFace model the server recognises faces with (services/arcface.py).

It is not in git. Run once after cloning, before `docker compose up -d --build`:  python scripts/fetch_face_model.py
Without it nobody is recognised: no face login, no medicine visit. Downloads 289 MB, keeps one file of 174 MB, checked
against the SHA-256 the app pins. Source and licence (research only): models/face_recognition/arcface/SOURCE.md.
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.services import arcface_file   # noqa: E402  (standard library only)

TARGET = ROOT / "models/face_recognition/arcface" / arcface_file.NAME

try:
    arcface_file.check_file(TARGET)
    print(f"ok        {TARGET.name}")
except (OSError, ValueError):
    print(f"download  {arcface_file.URL}")
    arcface_file.fetch(TARGET)
    print(f"fetched   {TARGET.name} ({TARGET.stat().st_size // 1024} KB)")
