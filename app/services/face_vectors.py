"""Face vectors: face login's gallery is built from the arcface_vector table, not from photos (8 Nov 2026).

A vector is ArcFace's answer for one registration photo (services/arcface.py): 512 float32 numbers, stored as 2048
little-endian bytes. The gallery is a FacesDatabase (the same object, made without reading any folder): each label's
closest vector, then the closest label (MIN_DIST), with FACE_MATCH_THRESHOLD. Vectors and labels are never logged.

Each model has a table of its own, so the vectors of two models can never meet: face_vector holds those of Intel's
face-reidentification-retail-0095, used until 19 Dec 2026. Nothing reads its numbers, only whether an account has some;
they stay so that the previous server version still knows everybody when it is put back. An account that has only those
must register again, and status() is the one answer to "is this face registered".
"""

import asyncio
import logging
import os
import re
from pathlib import Path

import numpy as np

from app import config
from app.database import get_pool
from app.services import face_recognition_service as frs
from app.services.arcface import VECTOR_SIZE

log = logging.getLogger(__name__)

VECTOR_BYTES = VECTOR_SIZE * 4   # float32

# The label is the owning account's, never the row's own face_label: face login maps a matched label to the account
# with that "user".face_label, so a row whose stored label differed would otherwise log in as another account.
ROWS_SQL = ('SELECT u.face_label, f.vector FROM arcface_vector f JOIN "user" u USING (u_id) '
            'WHERE u.user_active = TRUE ORDER BY vector_id')
LABELS_SQL = 'SELECT DISTINCT lower(u.face_label) AS label FROM arcface_vector f JOIN "user" u USING (u_id)'
OLD_VECTORS_SQL = "EXISTS (SELECT 1 FROM face_vector o WHERE o.u_id = u.u_id)"
# before: a face was registered at some time, with whichever model. "user".face_enrolled alone does not say it: the
# conversion of old photos (9 Nov 2026) wrote the rows without it.
STATUS_SQL = (f'SELECT u.u_id, (u.face_enrolled OR {OLD_VECTORS_SQL}) AS before, '
              '(SELECT count(*) FROM arcface_vector f WHERE f.u_id = u.u_id) AS count, '
              'EXISTS (SELECT 1 FROM reachy_device d WHERE d.u_id = u.u_id AND d.revoked_at IS NULL) AS robot '
              'FROM "user" u WHERE u.user_active = TRUE')
# Active accounts whose old vectors were their only way in: no new ones, and email login needs an email and a password.
# scripts/install.sh asks it too, before a server with ArcFace replaces one without.
LOCKED_OUT_SQL = (f'SELECT count(*) FROM "user" u WHERE u.user_active = TRUE AND {OLD_VECTORS_SQL} '
                  'AND NOT EXISTS (SELECT 1 FROM arcface_vector f WHERE f.u_id = u.u_id) '
                  'AND (u.email IS NULL OR u.password_hash IS NULL)')
PHOTO_EXTENSIONS = ("jpg", "png")   # FacesDatabase.IMAGE_EXTENSIONS


def to_bytes(desc) -> bytes:
    desc = np.asarray(desc)
    if desc.size != VECTOR_SIZE:
        raise ValueError(f"a face vector has {VECTOR_SIZE} numbers")
    return desc.astype("<f4").tobytes()


def from_bytes(b: bytes) -> np.ndarray:
    if len(b) != VECTOR_BYTES:
        raise ValueError(f"a face vector is {VECTOR_BYTES} bytes")
    return np.frombuffer(b, "<f4")


def build_gallery(rows: list[tuple[str, bytes]]):
    """A FacesDatabase whose .database is one Identity(label, [vectors]) per lower-case label, in row order.
    A row that is not a vector is left out and counted in one WARNING (never its label)."""
    frs._load_imports()
    gallery = object.__new__(frs.FacesDatabase)
    gallery.database = []
    by_label = {}
    skipped = 0
    for label, raw in rows:
        try:
            vector = from_bytes(raw)
        except (TypeError, ValueError):
            skipped += 1
            continue
        label = label.lower()
        identity = by_label.get(label)
        if identity is None:
            identity = by_label[label] = frs.FacesDatabase.Identity(label, [])
            gallery.database.append(identity)
        identity.descriptors.append(vector)
    if skipped:
        log.warning("face vectors: %d row(s) skipped, not a %d-byte vector", skipped, VECTOR_BYTES)
    return gallery


async def fetch_rows(conn) -> list[tuple[str, bytes]]:
    """The vectors of active accounts, oldest first, each with its owning account's face_label."""
    return [(row["face_label"], row["vector"]) for row in await conn.fetch(ROWS_SQL)]


async def reload(pool=None) -> int:
    """Read the vectors and give face login the gallery built from them. Returns the number of labels."""
    async with (pool or get_pool()).acquire() as conn:
        rows = await fetch_rows(conn)
    gallery = build_gallery(rows)
    service = frs.FaceRecognitionService.get_instance()
    await asyncio.to_thread(service.load_gallery, gallery)   # waits for the service lock off the event loop
    return len(gallery)


def _status(row) -> dict:
    """enrolled: the server can recognise the account's face now (count vectors). again: it could once, but the
    vectors are an earlier model's, so the person must register again. ask: the person should be asked to register:
    that, or a robot is paired and cannot recognise its patient."""
    enrolled = row["count"] > 0
    again = not enrolled and bool(row["before"])
    return {"enrolled": enrolled, "count": row["count"], "again": again,
            "ask": again or (not enrolled and bool(row["robot"]))}


async def status(conn, u_id: int) -> dict:
    """Whether this account's face is registered (_status). The one owner: pages, routes and logs ask here."""
    row = await conn.fetchrow(STATUS_SQL + " AND u.u_id = $1", u_id)
    return _status(row or {"count": 0, "before": False, "robot": False})


async def to_ask(pool=None) -> list[int]:
    """The active accounts whose person should register a face (status()'s ask), by account number."""
    async with (pool or get_pool()).acquire() as conn:
        return [row["u_id"] for row in await conn.fetch(STATUS_SQL + " ORDER BY u.u_id") if _status(row)["ask"]]


async def locked_out(pool=None) -> int:
    """How many active accounts cannot log in at all until their face is registered again (LOCKED_OUT_SQL)."""
    async with (pool or get_pool()).acquire() as conn:
        return await conn.fetchval(LOCKED_OUT_SQL)


async def photos_without_vectors(pool=None, folder=None) -> int:
    """How many photos in the face photo folder have a label with no vector rows (not converted yet, or skipped by
    the conversion).
    Labels are read from the file names as FacesDatabase reads them; temporary dot files are not photos."""
    folder = Path(folder or config.FACE_GALLERY_DIR)
    if not folder.is_dir():
        return 0
    labels = [re.split(r"-\d+$", os.path.splitext(name)[0])[0].lower() for name in os.listdir(folder)
              if not name.startswith(".") and name.split(".")[-1] in PHOTO_EXTENSIONS]
    if not labels:
        return 0
    async with (pool or get_pool()).acquire() as conn:
        converted = {row["label"] for row in await conn.fetch(LABELS_SQL)}
    return sum(label not in converted for label in labels)
