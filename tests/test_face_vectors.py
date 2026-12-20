"""Face vectors: face login's gallery comes from the arcface_vector table, not the photo folder (8 Nov, 19 Dec 2026)."""

import asyncio
import logging
import sys
import threading
import types
from pathlib import Path

_asyncpg_stub = types.ModuleType("asyncpg")
_asyncpg_stub.Pool = object
sys.modules.setdefault("asyncpg", _asyncpg_stub)

import numpy as np
import pytest

from app import config
from app.services import face_recognition_service as frs
from app.services.arcface import MODEL_SHA256, VECTOR_SIZE
from app.services.face_login import FaceBox
from app.services.face_recognition_service import FaceRecognitionService

REPO = Path(__file__).resolve().parent.parent

# The previous model's table, as the previous server version creates it: it must be able to come back, so this one never
# changes it.
OLD_STATEMENT = """CREATE TABLE IF NOT EXISTS face_vector (
    vector_id BIGSERIAL PRIMARY KEY,
    u_id INTEGER NOT NULL REFERENCES "user"(u_id) ON DELETE CASCADE,
    face_label VARCHAR(100) NOT NULL,
    vector BYTEA NOT NULL CHECK (octet_length(vector) = 1024),
    source VARCHAR(10) NOT NULL CHECK (source IN ('enroll', 'photo')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_face_vector_user ON face_vector(u_id, created_at DESC);"""
STATEMENT = """CREATE TABLE IF NOT EXISTS arcface_vector (
    vector_id BIGSERIAL PRIMARY KEY,
    u_id INTEGER NOT NULL REFERENCES "user"(u_id) ON DELETE CASCADE,
    vector BYTEA NOT NULL CHECK (octet_length(vector) = 2048),
    source VARCHAR(10) NOT NULL CHECK (source IN ('enroll', 'photo')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_arcface_vector_user ON arcface_vector(u_id);"""

FRAME = np.zeros((240, 320, 3), dtype=np.uint8)


@pytest.fixture
def face_vectors():
    pytest.importorskip("openvino")
    pytest.importorskip("scipy")
    frs._load_imports()
    from app.services import face_vectors as module
    return module


def _vec(seed: int) -> np.ndarray:
    return np.random.default_rng(seed).standard_normal(VECTOR_SIZE).astype(np.float32)


def test_each_models_table_is_pinned():
    sql = (REPO / "sql" / "init.sql").read_text(encoding="utf-8").replace("\r\n", "\n")
    for statement in (OLD_STATEMENT, STATEMENT):
        assert sql.count(statement) == 1
        assert sql.index(statement) > sql.index('CREATE TABLE IF NOT EXISTS "user"')
    # These two tables are made when missing and never altered: no lock on them, or on "user", at an ordinary start.
    assert sql.count("CREATE TABLE IF NOT EXISTS face_vector ") == sql.count("CREATE TABLE IF NOT EXISTS arcface_vector ") == 1
    assert "ALTER TABLE face_vector" not in sql and "ALTER TABLE arcface_vector" not in sql


def test_another_model_needs_another_table():
    """The vectors of two models must never be compared, and a model with 512 numbers too would pass every size check.
    So changing the model's file means a new table beside arcface_vector (and this test), not only a new SHA-256."""
    assert MODEL_SHA256 == "4c06341c33c2ca1f86781dab0e829f88ad5b64be9fba56e56bc9ebdefc619e43"
    from app.services import face_vectors as module
    assert all("arcface_vector" in sql for sql in (module.ROWS_SQL, module.LABELS_SQL, module.STATUS_SQL))


def test_nothing_reads_the_previous_models_numbers():
    """Only whether an account has such rows counts (face_vectors), and how many (the export)."""
    import re
    old = re.compile(r".*\b(?:FROM|INTO|TABLE|JOIN|UPDATE)\s+face_vector\b")
    reads = [(path.name, line) for path in (REPO / "app").rglob("*.py")
             for line in old.findall(path.read_text(encoding="utf-8"))]
    assert reads and all(name == "face_vectors.py" and "EXISTS (SELECT 1 FROM face_vector" in line for name, line in reads)
    assert '("face_vectors_old_model", "face_vector")' in (REPO / "app/routers/api_account.py").read_text(encoding="utf-8")


def test_whether_a_face_is_registered_has_one_owner():
    """Only face_vectors turns "user".face_enrolled (registered at some time) and the rows into "registered now"."""
    reads = [path.name for path in (REPO / "app").rglob("*.py")
             if "u.face_enrolled" in (text := path.read_text(encoding="utf-8"))
             or 'row["face_enrolled"]' in text or "count(*) FROM arcface_vector" in text]
    assert sorted(reads) == ["convert_face_gallery.py", "face_vectors.py"]   # the conversion counts an account's rows


@pytest.mark.parametrize("count, before, robot, enrolled, again, ask", [
    (3, True, True, True, False, False),
    (0, True, False, False, True, True),    # registered with the previous model only
    (0, False, True, False, False, True),   # a robot that cannot recognise its patient
    (0, False, False, False, False, False)])
def test_what_registered_means(count, before, robot, enrolled, again, ask):
    from app.services import face_vectors as module

    class Conn:
        async def fetchrow(self, sql, u_id):
            assert sql == module.STATUS_SQL + " AND u.u_id = $1" and u_id == 7
            return {"u_id": 7, "count": count, "before": before, "robot": robot}

        async def fetch(self, sql):
            assert sql == module.STATUS_SQL + " ORDER BY u.u_id"
            return [await self.fetchrow(module.STATUS_SQL + " AND u.u_id = $1", 7)]

    assert asyncio.run(module.status(Conn(), 7)) == {"enrolled": enrolled, "count": count, "again": again, "ask": ask}
    assert asyncio.run(module.to_ask(_Pool(Conn()))) == ([7] if ask else [])


def test_round_trip_is_exact(face_vectors):
    desc = _vec(1)
    raw = face_vectors.to_bytes(desc)
    assert isinstance(raw, bytes) and len(raw) == 2048
    back = face_vectors.from_bytes(raw)
    assert back.dtype == np.float32 and back.shape == (VECTOR_SIZE,)
    assert np.array_equal(back, desc)
    with pytest.raises(ValueError):
        face_vectors.from_bytes(raw[:1000])


def test_build_gallery_groups_labels_like_faces_database(face_vectors):
    a, b, c = _vec(1), _vec(2), _vec(3)
    rows = [("Pearl", face_vectors.to_bytes(a)), ("jane", face_vectors.to_bytes(b)),
            ("pearl", face_vectors.to_bytes(c))]
    gallery = face_vectors.build_gallery(rows)
    assert isinstance(gallery, frs.FacesDatabase)
    assert len(gallery) == 2
    assert gallery[0].label == "pearl" and gallery[1].label == "jane"
    assert isinstance(gallery[0], frs.FacesDatabase.Identity)
    assert [np.array_equal(x, y) for x, y in zip(gallery[0].descriptors, (a, c))] == [True, True]
    # match_enrollment_face takes a shallow copy and replaces .database on it.
    import copy
    view = copy.copy(gallery)
    view.database = [gallery[1]]
    assert len(view) == 1 and len(gallery) == 2


def test_gallery_matches_like_the_folder_gallery(face_vectors):
    rows = [("ferdi", _vec(10)), ("ferdi", _vec(11)), ("aisha", _vec(12)), ("ab", _vec(13))]
    folder = object.__new__(frs.FacesDatabase)   # as FacesDatabase builds it from <label>-<i>.jpg
    folder.database = []
    folder.fg_path = str(REPO / "nowhere")
    for i, (label, vec) in enumerate(rows):
        folder.add_item(vec, f"{label}-{i}")
    gallery = face_vectors.build_gallery([(label, face_vectors.to_bytes(vec)) for label, vec in rows])
    assert [i.label for i in gallery.database] == [i.label for i in folder.database]
    queries = [_vec(10) + 0.1 * _vec(99), _vec(12), _vec(50), _vec(13) * 2]
    assert gallery.match_faces(queries, "MIN_DIST") == folder.match_faces(queries, "MIN_DIST")


def test_empty_table_gives_an_empty_gallery(face_vectors):
    gallery = face_vectors.build_gallery([])
    assert len(gallery) == 0
    service = object.__new__(FaceRecognitionService)
    service.lock = threading.RLock()
    service.face_id = types.SimpleNamespace(faces_database=gallery)
    assert service.match_box(FRAME, FaceBox(100, 50, 100, 100, 0.9)) == (None, None)


def test_a_bad_row_is_skipped(face_vectors, caplog):
    good = face_vectors.to_bytes(_vec(1))
    with caplog.at_level(logging.WARNING):
        gallery = face_vectors.build_gallery([("secretlabel", b"\0" * 1024), ("pearl", good)])
    assert len(gallery) == 1 and gallery[0].label == "pearl"
    assert "1 row" in caplog.text
    assert "secretlabel" not in caplog.text and "pearl" not in caplog.text


class _Conn:
    def __init__(self, rows, labels=()):
        self.rows = rows
        self.labels = labels
        self.sql = []

    async def fetch(self, sql, *args):
        self.sql.append(" ".join(sql.split()))
        if "DISTINCT" in sql:
            return [{"label": label} for label in self.labels]
        return [{"face_label": label, "vector": vector} for label, vector in self.rows]


class _Pool:
    def __init__(self, conn):
        self.conn = conn

    def acquire(self):
        conn = self.conn

        class Ctx:
            async def __aenter__(self):
                return conn

            async def __aexit__(self, *exc):
                return False
        return Ctx()


def test_reload_fetches_active_rows_and_loads_them(face_vectors, monkeypatch):
    conn = _Conn([("pearl", face_vectors.to_bytes(_vec(1))), ("jane", face_vectors.to_bytes(_vec(2))),
                  ("pearl", face_vectors.to_bytes(_vec(3)))])
    loaded = []
    service = types.SimpleNamespace(load_gallery=loaded.append)
    monkeypatch.setattr(FaceRecognitionService, "get_instance", classmethod(lambda cls: service))
    assert asyncio.run(face_vectors.reload(_Pool(conn))) == 2
    assert conn.sql == ['SELECT u.face_label, f.vector FROM arcface_vector f JOIN "user" u USING (u_id) '
                        'WHERE u.user_active = TRUE ORDER BY vector_id']
    (gallery,) = loaded
    assert [i.label for i in gallery.database] == ["pearl", "jane"]


class _JoinConn:
    """arcface_vector rows (u_id, another label, vector) joined to "user" rows {u_id: (face_label, active)} the way
    the query's SELECT list says: u.face_label gives the owner's label, f.face_label the row's own."""

    def __init__(self, vectors, users):
        self.vectors = vectors
        self.users = users

    async def fetch(self, sql, *args):
        owner = "u.face_label" in sql.split("FROM")[0]
        return [{"face_label": self.users[u_id][0] if owner else stored, "vector": vector}
                for u_id, stored, vector in self.vectors if self.users[u_id][1]]


def test_gallery_label_comes_from_the_owning_account(face_vectors, monkeypatch):
    # A row whose stored face_label differs from its owner's (a rename, a bad writer, a hand edit) must never match
    # as the account that owns the stored label: face login maps a label to "user".face_label.
    victim, owner = _vec(1), _vec(2)
    conn = _JoinConn([(1, "victim", face_vectors.to_bytes(owner)), (2, "victim", face_vectors.to_bytes(victim))],
                     {1: ("Mallory", True), 2: ("victim", True)})
    loaded = []
    monkeypatch.setattr(FaceRecognitionService, "get_instance",
                        classmethod(lambda cls: types.SimpleNamespace(load_gallery=loaded.append)))
    assert asyncio.run(face_vectors.reload(_Pool(conn))) == 2
    (gallery,) = loaded
    assert [i.label for i in gallery.database] == ["mallory", "victim"]
    assert np.array_equal(gallery[0].descriptors[0], owner) and len(gallery[1].descriptors) == 1
    (index, distance), = gallery.match_faces([owner], "MIN_DIST")
    assert gallery[index].label == "mallory" and distance == pytest.approx(0.0, abs=1e-6)


def test_photos_without_vectors_counts_only_unconverted_labels(face_vectors, tmp_path):
    for name in ("pearl-0.jpg", "pearl-1.jpg", "jane-0.jpg", "Jane-1.png", "kim-0.jpg", ".kim-ab12-0.jpg",
                 ".gitkeep", "notes.txt"):
        (tmp_path / name).write_bytes(b"x")
    conn = _Conn([], labels=("pearl",))
    assert asyncio.run(face_vectors.photos_without_vectors(_Pool(conn), tmp_path)) == 3
    assert asyncio.run(face_vectors.photos_without_vectors(_Pool(conn), tmp_path / "missing")) == 0


def test_load_gallery_sets_the_gallery_under_the_lock(face_vectors, monkeypatch):
    monkeypatch.setattr(FaceRecognitionService, "_available", True)
    service = object.__new__(FaceRecognitionService)
    service.lock = threading.RLock()
    seen = []

    def set_faces_database(gallery):
        seen.append((gallery, service.lock._is_owned()))
    service.face_id = types.SimpleNamespace(set_faces_database=set_faces_database)
    gallery = face_vectors.build_gallery([])
    service.load_gallery(gallery)
    assert seen == [(gallery, True)]


def test_service_starts_empty_and_lifespan_loads_rows(face_vectors, monkeypatch, caplog):
    # The constructor no longer reads the folder: FacesDatabase.__init__ (the folder reader) must not run.
    class NoFolder(frs.FacesDatabase):
        def __init__(self, *args, **kwargs):
            raise AssertionError("the photo folder was read")

    class Model:
        def __init__(self, *args, **kwargs):
            self.faces_database = None

        def deploy(self, *args, **kwargs):
            pass

        def set_faces_database(self, database):
            self.faces_database = database

    monkeypatch.setattr(frs, "_load_imports", lambda: None)
    monkeypatch.setattr(frs, "Core", lambda: None)
    for name in ("FaceDetector", "LandmarksDetector", "ArcFace"):
        monkeypatch.setattr(frs, name, Model)
    monkeypatch.setattr(frs, "FacesDatabase", NoFolder)
    monkeypatch.setattr(FaceRecognitionService, "_available", False)
    service = FaceRecognitionService()
    assert FaceRecognitionService._available is True
    assert isinstance(service.face_id.faces_database, NoFolder) and len(service.face_id.faces_database) == 0
    assert not hasattr(FaceRecognitionService, "reload_gallery")   # removed: the rows are the gallery

    # The lifespan loads the rows after FaceRecognitionService.get_instance(), then warns about unconverted photos.
    from app import main
    calls = []

    async def nothing(*args, **kwargs):
        return None

    async def reload(pool=None):
        calls.append("reload")
        return 2

    async def unconverted(pool=None, folder=None):
        calls.append("folder")
        return 3

    _stub_lifespan(monkeypatch, main, nothing)
    monkeypatch.setattr(main, "FaceRecognitionService",
                        types.SimpleNamespace(get_instance=lambda: calls.append("face")))
    monkeypatch.setattr(main.face_vectors, "reload", reload)
    monkeypatch.setattr(main.face_vectors, "photos_without_vectors", unconverted)

    async def to_ask(pool=None):
        calls.append("ask")
        return [1, 35]

    async def locked_out(pool=None):
        return 1
    monkeypatch.setattr(main.face_vectors, "to_ask", to_ask)
    monkeypatch.setattr(main.face_vectors, "locked_out", locked_out)

    async def start_and_stop():
        async with main.lifespan(main.app):
            pass

    with caplog.at_level(logging.INFO):
        asyncio.run(start_and_stop())
    assert calls == ["face", "reload", "folder", "ask"]
    # Who must register again: the account numbers in the log, only how many on the public /health.
    assert any("account(s) 1, 35 have no usable face vector" in r.getMessage() for r in caplog.records)
    stage = main.startup_report.summary()["stages"]["faces"]
    assert stage["ok"] is False and stage["detail"].startswith("2 account(s) must register their face")
    assert "35" not in stage["detail"]
    assert "1 of them cannot log in at all" in stage["detail"]
    warnings = [r.getMessage() for r in caplog.records if r.levelname == "WARNING" and "conversion" in r.getMessage()]
    assert len(warnings) == 1 and "3 face photo" in warnings[0]
    # Not converted yet, or skipped by the conversion (never "run the conversion" for ever), and the robot and the
    # intake monitor's face check use the same gallery.
    assert "not converted yet, or skipped by the conversion" in warnings[0]
    assert "run the conversion" not in warnings[0]
    assert "robot" in warnings[0] and "intake monitor" in warnings[0]
    assert any("2 label" in r.getMessage() for r in caplog.records if r.levelname == "INFO")


def test_a_failed_gallery_load_never_stops_the_start(face_vectors, monkeypatch, caplog):
    from app import main

    async def nothing(*args, **kwargs):
        return None

    async def broken(pool=None):
        raise RuntimeError("dbSECRET")

    _stub_lifespan(monkeypatch, main, nothing)
    monkeypatch.setattr(main, "FaceRecognitionService", types.SimpleNamespace(get_instance=lambda: None))
    monkeypatch.setattr(main.face_vectors, "reload", broken)
    monkeypatch.setattr(main.face_vectors, "photos_without_vectors", broken)
    monkeypatch.setattr(main.face_vectors, "to_ask", broken)

    async def start_and_stop():
        async with main.lifespan(main.app):
            pass

    with caplog.at_level(logging.WARNING):
        asyncio.run(start_and_stop())
    assert "the face vectors were not loaded (RuntimeError)" in caplog.text
    assert "the photo folder check failed (RuntimeError)" in caplog.text
    assert "who must register a face could not be read (RuntimeError)" in caplog.text
    stage = main.startup_report.summary()["stages"]["faces"]
    assert stage["ok"] is False and "nobody is recognised" in stage["detail"]
    assert "dbSECRET" not in caplog.text


def _stub_lifespan(monkeypatch, main, nothing):
    """Everything else the lifespan calls, as tests/test_ai_startup.py stubs it."""
    from app.services import ai_settings, ai_store

    class Pool:
        def acquire(self):
            return _Pool("conn").acquire()

    monkeypatch.setattr(ai_settings, "_snapshot", None)
    monkeypatch.setattr(main, "run_startup_checks", lambda: [])
    monkeypatch.setattr(main, "init_pool", nothing)
    monkeypatch.setattr(main, "close_pool", nothing)
    monkeypatch.setattr(main, "get_pool", lambda: Pool())
    monkeypatch.setattr(main, "check_restore_state", nothing)
    monkeypatch.setattr(main, "check_ai_settings", lambda snapshot: [])
    monkeypatch.setattr(main, "register_documents", nothing)
    monkeypatch.setattr(ai_store, "seed_from_env", nothing)
    monkeypatch.setattr(ai_store, "fill_openrouter_keys_from_env", nothing)

    from test_ai_startup import _snapshot

    async def load(conn):
        return _snapshot()

    monkeypatch.setattr(ai_store, "load", load)
    monkeypatch.setattr(main.line_pause, "load", nothing)
    monkeypatch.setattr(main.line_photo, "sweep_stale", nothing)
    for service in ("EmotionService", "OCRService", "LineService", "IntakeDetectionService", "LandmarkService"):
        monkeypatch.setattr(main, service, types.SimpleNamespace(get_instance=lambda: None))
    for name in ("start_scheduler", "stop_scheduler"):
        monkeypatch.setattr(main, name, lambda: None)
    for name in ("start_dispatcher", "stop_dispatcher"):
        monkeypatch.setattr(main, name, nothing)
    monkeypatch.setattr(main.reminders, "reload", nothing)
    monkeypatch.setattr(main.startup_report, "finish_in_background", lambda *a, **k: None)
