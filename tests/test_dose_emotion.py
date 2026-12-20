"""Facial expression during each dose session: scoring a covered mouth, the per-dose result, and when it is written."""

import asyncio
import datetime
import inspect
import json
import sys
import time
import types

import pytest

_asyncpg_stub = types.ModuleType("asyncpg")
_asyncpg_stub.Pool = object
sys.modules.setdefault("asyncpg", _asyncpg_stub)

from tests.test_monitor_backend import _Faces, _hand, _jpeg, _packet as _backend_packet  # noqa: E402

from app import config  # noqa: E402
from app.routers import api_emotion, api_history, api_medications  # noqa: E402
from app.services import dose_emotion, intake_repository, monitor_service as service  # noqa: E402
from app.services.emotion_service import LABELS  # noqa: E402
from app.services.monitor_service import MonitorRegistry  # noqa: E402

UTC = datetime.timezone.utc


def _probs(winner: str, score: float = 0.9) -> dict:
    rest = (1.0 - score) / (len(LABELS) - 1)
    return {name: (score if name == winner else rest) for name in LABELS}


def _session(registry=None, intk_id=11, client_type="browser"):
    registry = registry or MonitorRegistry()
    return registry, registry.start(7, intk_id, "Pearl", "Pearl", client_type=client_type)


def _add(state, t, winner, occluded=False, source="server", score=0.9):
    dose_emotion.add_sample(state, t, _probs(winner, score), occluded, source)


# ── summarize (pure) ─────────────────────────────────────────────────────────

def _summary(samples, event, now=1000.0):
    state = types.SimpleNamespace(emotion_samples=[], emotion_totals=dose_emotion.new_totals())
    for t, winner, occluded in samples:
        _add(state, t, winner, occluded)
    return dose_emotion.summarize(state.emotion_samples, state.emotion_totals, event, now)


def test_the_result_prefers_uncovered_faces_just_before_and_after_the_intake():
    # Approach at 100 s, hand away at 102 s. Covered frames in between read 'angry' (the measured bias).
    result = _summary([(90.0, "sad", False),                                   # before the 5 s window
                       (96.0, "happy", False), (98.0, "happy", False),        # before
                       (100.5, "angry", True), (101.0, "angry", True), (101.5, "neutral", False),   # during
                       (103.0, "happy", False), (106.0, "neutral", False),    # after
                       (110.0, "sad", False)], event=(100.0, 102.0))          # after the window
    assert result["basis"] == "event" and result["basis_samples"] == 4
    assert result["dominant"] == "happy"
    assert result["samples"] == 9 and result["unoccluded_samples"] == 7
    assert result["occluded_share"] == pytest.approx(2 / 7, abs=1e-3)       # over the 7 samples of [95, 107]
    phases = result["phases"]
    assert phases["before"]["n"] == 2 and phases["before"]["dominant"] == "happy"
    assert phases["during"]["n"] == 3 and phases["during"]["n_unoccluded"] == 1
    assert phases["during"]["dominant"] == "neutral" and phases["during"]["occluded"] is False
    assert phases["after"]["n"] == 2 and phases["event_seconds"] == 2.0
    assert set(result["probabilities"]) == set(LABELS)
    assert result["timeline"]["origin"] == "event_start"
    assert [point[0] for point in result["timeline"]["points"]] == [-10.0, -4.0, -2.0, 0.5, 1.0, 1.5, 3.0, 6.0, 10.0]
    assert result["timeline"]["points"][3][1:] == [LABELS.index("angry"), 0.9, True]


def test_a_phase_with_only_covered_faces_is_reported_as_occluded():
    result = _summary([(99.0, "happy", False), (100.5, "angry", True), (101.0, "angry", True),
                       (103.0, "happy", False)], event=(100.0, 102.0))
    during = result["phases"]["during"]
    assert during["occluded"] is True and during["dominant"] == "angry" and during["occluded_share"] == 1.0
    assert result["basis"] == "event" and result["dominant"] == "happy"


def test_basis_falls_back_to_the_intake_itself_then_the_session_then_covered_faces():
    # One uncovered face around the event is not enough; with the one during the intake it is 'event_during'.
    during = _summary([(99.0, "sad", False), (101.0, "sad", False), (101.5, "angry", True)], event=(100.0, 102.0),
                      now=110.0)
    assert during["basis"] == "event_during" and during["basis_samples"] == 2 and during["dominant"] == "sad"
    # Nothing uncovered near the event: the session's uncovered faces (of its last KEEP_SECONDS).
    session = _summary([(20.0, "happy", False), (101.0, "angry", True)], event=(100.0, 102.0), now=110.0)
    assert session["basis"] == "session" and session["dominant"] == "happy" and session["basis_samples"] == 1
    # Nothing uncovered at all: the covered faces of the event window, flagged mostly covered.
    covered = _summary([(20.0, "neutral", True), (101.0, "angry", True)], event=(100.0, 102.0), now=110.0)
    assert covered["basis"] == "occluded_only" and covered["dominant"] == "angry" and covered["basis_samples"] == 1
    assert dose_emotion.mostly_occluded(covered["basis"], covered["occluded_share"])
    nothing = _summary([], event=(100.0, 102.0))
    assert nothing["basis"] == "none" and nothing["dominant"] is None and nothing["probabilities"] is None


def test_the_session_basis_covers_only_the_last_two_minutes():
    # A browser session left open: an hour-old face never feeds the result ("at medication time").
    result = _summary([(0.0, "happy", False), (1.0, "happy", False), (3500.0, "sad", False), (3590.0, "sad", True)],
                      event=None, now=3600.0)
    assert result["basis"] == "session" and result["dominant"] == "sad" and result["basis_samples"] == 1
    assert result["samples"] == 4 and result["occluded_share"] == 0.5                # over the last 120 s
    assert [point[0] for point in result["timeline"]["points"]] == [-100.0, -10.0]
    # Only covered faces in that stretch: those, flagged.
    covered = _summary([(0.0, "happy", False), (3590.0, "angry", True)], event=None, now=3600.0)
    assert covered["basis"] == "occluded_only" and covered["dominant"] == "angry"


def test_without_an_event_the_session_counts_and_the_timeline_ends_at_resolution():
    result = _summary([(950.0, "happy", False), (960.0, "happy", False), (970.0, "angry", True),
                       (980.0, "neutral", True)], event=None, now=1000.0)
    assert result["basis"] == "session" and result["dominant"] == "happy" and result["phases"] is None
    assert result["occluded_share"] == 0.5
    assert result["timeline"]["origin"] == "resolved"
    assert [point[0] for point in result["timeline"]["points"]] == [-50.0, -40.0, -30.0, -20.0]


def test_timeline_is_capped_and_keeps_both_ends():
    samples = [(100.0 + i * 0.05, "happy", i % 2 == 0) for i in range(300)]
    result = _summary(samples, event=(105.0, 106.0))
    points = result["timeline"]["points"]
    assert len(points) == dose_emotion.TIMELINE_MAX_POINTS
    assert points[0][0] == -5.0 and points[-1][0] == pytest.approx(9.95)


def test_samples_keep_two_minutes_but_the_totals_cover_the_whole_session():
    _, state = _session()
    for i in range(300):
        _add(state, float(i), "happy", occluded=i % 3 == 0, source="robot")
    assert state.emotion_samples[0][0] >= 299 - dose_emotion.KEEP_SECONDS
    assert state.emotion_totals["n"] == 300 and state.emotion_totals["occluded"] == 100
    assert state.emotion_totals["robot"] == 300 and state.emotion_totals["server"] == 0


def test_probabilities_missing_a_class_count_as_zero():
    assert dose_emotion.unoccluded_mean([(1.0, {"happy": 1.0}, False, "server")], since=0.0)["sad"] == 0.0
    assert dose_emotion.unoccluded_mean([(1.0, {"happy": 1.0}, True, "server")], since=0.0) is None


@pytest.mark.parametrize("status,source,recorded_here,expected", [
    ("taken", None, True, "recorded"),
    ("taken", None, False, "taken_other"),
    ("pending_confirmation", "degraded", False, "sent_to_family"),
    ("pending_confirmation", "patient_claim", False, "patient_claim"),
    ("taken", "uncertain_detection", False, "sent_to_family"),     # family already answered 'taken'
    ("pending", "patient_claim", False, "patient_claim"),          # family answered 'not taken'
    ("pending_confirmation", None, False, "sent_to_family"),
    ("skipped", None, False, "skipped"),
    ("pending", None, False, "unresolved"),
    ("missed", None, False, "unresolved"),
])
def test_outcome_mapping(status, source, recorded_here, expected):
    assert dose_emotion.outcome_for(status, source, recorded_here) == expected
    assert expected in dose_emotion.OUTCOMES


def test_chip_parses_jsonb_text_and_flags_mostly_covered():
    value = json.dumps({"dominant": "sad", "score": 0.7, "occluded_share": 0.6, "basis": "event", "basis_samples": 9})
    chip = dose_emotion.chip(value)
    assert chip["mostly_occluded"] is True and chip["uncertain"] is False      # flagged once, as covered
    clear = dose_emotion.chip({"dominant": "sad", "score": 0.7, "occluded_share": 0.2, "basis": "event",
                               "basis_samples": 9})
    assert clear["mostly_occluded"] is False and clear["uncertain"] is False
    assert dose_emotion.chip(None) is None


@pytest.mark.parametrize("basis_samples,score,expected", [
    (1, 0.9, True),       # one clear frame
    (3, 0.9, True),
    (4, 0.9, False),
    (20, 0.3, True),      # a weak top class (of 7)
    (20, 0.4, False),
])
def test_thin_evidence_is_flagged_uncertain(basis_samples, score, expected):
    chip = dose_emotion.chip({"dominant": "sad", "score": score, "occluded_share": 0.1, "basis": "session",
                              "basis_samples": basis_samples})
    assert chip["uncertain"] is expected
    assert dose_emotion.uncertain(basis_samples, None) is False                  # no result: nothing to flag


def test_phases_get_their_own_uncertain_flag():
    phases = dose_emotion.phase_flags({"before": {"n_unoccluded": 8, "score": 0.7, "occluded": False},
                                       "during": {"n_unoccluded": 0, "score": 0.6, "occluded": True},
                                       "after": {"n_unoccluded": 2, "score": 0.8, "occluded": False},
                                       "event_seconds": 1.5})
    assert [phases[name]["uncertain"] for name in ("before", "during", "after")] == [False, False, True]
    assert dose_emotion.phase_flags(None) is None


# ── face, voice and words (16 Nov 2026) ──────────────────────────────────────

def _face(top="sad", confidence=0.66, **flags):
    return {"top": top, "confidence": confidence, "uncertain": False, "mostly_occluded": False, **flags}


def _voice(sad=0.8, snr_db=25.0, n=2):
    probabilities = {name: (sad if name == "sad" else (1 - sad) / 6) for name in LABELS}
    return {"n": n, "top": max(probabilities, key=probabilities.get), "confidence": max(probabilities.values()),
            "probabilities": probabilities, "weight": dose_emotion.voice_weight(snr_db), "snr_db": snr_db}


def _words(top="sad", p=0.8):
    return {"n": 1, "top": top, "confidence": p, "probabilities": _probs(top, p)}


def test_snapshot_reads_the_live_dose_session_at_filing():
    """A request the robot files is built before the dose's row exists: the snapshot is that row's face reading."""
    _, state = _session(client_type="reachy")
    now = time.monotonic()
    state.last_event = (now - 4.0, now - 2.0)
    for offset, winner, occluded in ((-8.0, "sad", False), (-6.0, "sad", False), (-5.0, "sad", False),
                                     (-3.0, "angry", True), (-1.5, "sad", False), (-1.0, "sad", False)):
        _add(state, now + offset, winner, occluded, score=0.7)
    face = dose_emotion.snapshot(state, now)
    summary = dose_emotion.summarize(state.emotion_samples, state.emotion_totals, state.last_event, now)
    assert face == {"top": "sad", "confidence": summary["dominant_score"], "basis": "event", "basis_samples": 5,
                    "samples": 6, "mostly_occluded": False, "uncertain": False, "source": "server_face"}
    # Thin evidence is flagged as the chip flags it, so family's line can leave it out.
    _, thin = _session(client_type="reachy")
    _add(thin, now - 1.0, "sad", score=0.9)
    assert dose_emotion.snapshot(thin, now)["uncertain"] is True


def test_snapshot_is_none_with_no_face():
    _, state = _session(client_type="reachy")
    assert dose_emotion.snapshot(state) is None


def test_a_reliable_face_alone_is_the_mood():
    assert dose_emotion.fuse_modalities(_face(), None, None) == {"label": "sad", "confidence": 0.66,
                                                                 "sources": ["face"]}
    assert dose_emotion.fuse_modalities(_face("happy", 0.7), None, None)["label"] == "happy"
    # Below EMOTION_MIN, or neutral: nothing clear, so neutral, with the face as what was read.
    assert dose_emotion.fuse_modalities(_face("sad", 0.45), None, None) == {"label": "neutral", "confidence": None,
                                                                           "sources": ["face"]}


@pytest.mark.parametrize("flags", [{"uncertain": True}, {"mostly_occluded": True}])
def test_an_uncertain_or_covered_face_is_never_used(flags):
    assert dose_emotion.fuse_modalities(_face(**flags), None, None) is None
    assert dose_emotion.fuse_modalities(_face(**flags), None, _words())["sources"] == ["words"]


def test_the_voice_alone_never_makes_a_negative_mood():
    """The voice model read faint noise as sad at 0.8-0.98 (8 Nov A/B): it may only strengthen a sad the face or the
    words found, never say it alone."""
    assert dose_emotion.fuse_modalities(None, _voice(sad=0.95, snr_db=30.0), None) is None
    with_calm_face = dose_emotion.fuse_modalities(_face("neutral", 0.7), _voice(sad=0.95, snr_db=30.0), None)
    assert with_calm_face == {"label": "neutral", "confidence": None, "sources": ["face"]}
    # A voice that heard no sadness is a calm reading of its own.
    assert dose_emotion.fuse_modalities(None, _voice(sad=0.1), None) == {"label": "neutral", "confidence": None,
                                                                         "sources": ["voice"]}


def test_the_voice_is_trusted_for_sadness_only_and_by_its_signal_to_noise_ratio():
    happy_voice = {**_voice(sad=0.05), "probabilities": _probs("happy", 0.9)}
    assert dose_emotion.fuse_modalities(_face("happy", 0.6), happy_voice, None)["sources"] == ["face"]
    assert dose_emotion.voice_weight(None) == dose_emotion.VOICE_UNKNOWN_WEIGHT
    assert dose_emotion.voice_weight(10.0) == 0.0 and dose_emotion.voice_weight(8.0) == 0.0
    assert dose_emotion.voice_weight(15.0) == 0.5 and dose_emotion.voice_weight(40.0) == 1.0
    noisy = dose_emotion.fuse_modalities(_face(), _voice(sad=0.9, snr_db=9.0), None)
    assert noisy == {"label": "sad", "confidence": 0.66, "sources": ["face"]}        # a noisy voice adds nothing
    # The server model's measured sad threshold (another module owns it; the two must agree).
    from app.services import voice_emotion
    assert dose_emotion.VOICE_SAD_MIN == voice_emotion.VOICE_MIN["sad"]


def test_agreeing_branches_strengthen_the_mood_and_list_every_source():
    fused = dose_emotion.fuse_modalities(_face("sad", 0.6), _voice(sad=0.8, snr_db=25.0), _words("sad", 0.8))
    assert fused["label"] == "sad" and fused["sources"] == ["face", "voice", "words"]
    assert fused["confidence"] == pytest.approx(1 - 0.4 * 0.2 * 0.2, abs=1e-3)
    half = dose_emotion.fuse_modalities(_face("sad", 0.6), _voice(sad=0.8, snr_db=15.0), None)
    assert half["confidence"] == pytest.approx(1 - 0.4 * (1 - 0.5 * 0.8), abs=1e-3)   # half-weight voice
    assert half["confidence"] < fused["confidence"]


def test_the_words_decide_when_they_carry_a_feeling():
    fused = dose_emotion.fuse_modalities(_face("happy", 0.7), None, _words("sad", 0.8))
    assert fused == {"label": "sad", "confidence": 0.8, "sources": ["words"]}
    # Words that name no feeling leave it to the face; unclear words never strengthen it.
    assert dose_emotion.fuse_modalities(_face("fear", 0.6), None, _words("neutral", 0.8))["sources"] == ["face"]
    assert dose_emotion.fuse_modalities(_face("sad", 0.6), None, _words("sad", 0.4)) == {
        "label": "sad", "confidence": 0.6, "sources": ["face"]}


def test_voice_and_words_are_kept_as_labels_and_numbers():
    _, state = _session(client_type="reachy")
    reading = {"probs": {"sad": 0.6, "worried": 0.1, "happy": 0.05, "angry": 0.05, "neutral": 0.1, "other": 0.1},
               "top": "sad", "confidence": 0.6, "seconds": 1.4, "ms": 400, "snr_db": 18.0}
    assert dose_emotion.add_voice(state, 100.0, reading) is True
    assert dose_emotion.add_voice(state, 101.0, {"top": "sad"}) is False             # no probabilities: nothing
    assert dose_emotion.add_voice(state, 101.0, None) is False
    ((t, probabilities, seconds, snr),) = state.voice_samples
    assert (t, seconds, snr) == (100.0, 1.4, 18.0) and set(probabilities) == set(LABELS)
    assert probabilities["fear"] == 0.1 and probabilities["disgust"] == probabilities["surprise"] == 0.05
    dose_emotion.add_words(state, 100.5, "worried")
    dose_emotion.add_words(state, 101.0, None)
    assert state.words_samples == [(100.5, "fear"), (101.0, "neutral")]
    for i in range(dose_emotion.BRANCH_CAP + 5):
        dose_emotion.add_words(state, 102.0 + i, None)
    assert len(state.words_samples) == dose_emotion.BRANCH_CAP


def test_the_branches_join_the_servers_readings_and_the_robots_summary():
    _, state = _session(client_type="reachy")
    loud = {"probs": {"sad": 0.7, "neutral": 0.3}, "seconds": 1.0, "snr_db": 30.0}
    quiet = {"probs": {"sad": 0.1, "neutral": 0.9}, "seconds": 1.0, "snr_db": 5.0}     # too noisy: no weight
    dose_emotion.add_voice(state, 100.0, loud)
    dose_emotion.add_voice(state, 101.0, quiet)
    dose_emotion.add_words(state, 100.0, "sad")
    robot = {"top": "neutral", "confidence": 0.5, "samples": 1,
             "voice": {"n": 2, "top": "sad", "confidence": 0.6, "probabilities": _probs("sad", 0.6)},
             "words": {"n": 1, "top": "sad", "confidence": 0.9, "probabilities": _probs("sad", 0.9)}}
    voice = dose_emotion.voice_branch(state, robot, since=0.0)
    assert voice["n"] == 4 and voice["from"] == ["server", "robot"] and voice["top"] == "sad"
    # loud (weight 1) and the robot's 2 (weight 0.5 each): the noisy reading counts for nothing.
    assert voice["probabilities"]["sad"] == pytest.approx((0.7 + 2 * 0.5 * 0.6) / 2.0, abs=1e-3)
    assert voice["weight"] == pytest.approx(2.0 / 4, abs=1e-3) and voice["snr_db"] == 17.5
    words = dose_emotion.words_branch(state, robot, since=0.0)
    assert words["n"] == 2 and words["top"] == "sad" and words["from"] == ["server", "robot"]
    assert words["probabilities"]["sad"] == pytest.approx((0.8 + 0.9) / 2, abs=1e-3)
    assert dose_emotion.voice_branch(state, robot, since=200.0)["from"] == ["robot"]   # old readings drop out
    assert dose_emotion.words_branch(state, None, since=200.0) is None
    # A robot branch that is not the contract's shape is ignored, never trusted.
    assert dose_emotion.robot_branch({"n": 3, "probabilities": "sad"}) is None
    assert dose_emotion.robot_branch({"top": "sad", "confidence": 0.7})["n"] == 1
    mood = dose_emotion.modalities(types.SimpleNamespace(voice_samples=[], words_samples=[], robot_mood=robot),
                                   _face("sad", 0.6), now=50.0)
    assert mood["robot_face"] == {"n": 1, "top": "neutral", "confidence": 0.5, "fused_samples": 0}
    assert mood["fused"]["label"] == "sad" and mood["fused"]["sources"] == ["face", "voice", "words"]
    deaf = dose_emotion.modalities(types.SimpleNamespace(robot_mood=robot), _face("sad", 0.6), now=50.0, hear=False)
    assert deaf["voice"] is None and deaf["words"] is None and deaf["fused"]["sources"] == ["face"]
    assert dose_emotion.modalities(types.SimpleNamespace(), None, now=50.0) is None


def test_the_schema_adds_the_modalities_column_after_the_table():
    from pathlib import Path

    schema = (Path(__file__).resolve().parents[1] / "sql" / "init.sql").read_text(encoding="utf-8")
    statement = "ALTER TABLE dose_emotion ADD COLUMN IF NOT EXISTS modalities JSONB;"
    assert statement in schema
    assert schema.index(statement) > schema.index("CREATE TABLE IF NOT EXISTS dose_emotion")
    assert "modalities" in dose_emotion.INSERT_SQL and "$22::jsonb" in dose_emotion.INSERT_SQL
    assert "'mood', de.modalities->'fused'" in dose_emotion.CHIP_SQL


# ── writing the result ───────────────────────────────────────────────────────

class _Conn:
    def __init__(self, facts=None, fail=False, consents=("core", "robot_camera")):
        self.facts = facts if facts is not None else {"intake_stats": "taken", "detection_method": "auto",
                                                       "confirmation_source": None, "recorded_here": True}
        self.fail = fail
        self.consents = consents
        self.inserted = []
        self.keys = set()
        self.facts_args = None

    async def fetch(self, query, *args):
        # consent_service.fetch_state: the latest row per scope; the scopes listed are granted at the current terms.
        assert "FROM consent" in query and args == (7,)
        return [{"scope": scope, "granted": True, "terms_version": config.TERMS_VERSION, "kind": "core",
                 "consent_id": index, "created_at": None} for index, scope in enumerate(self.consents)]

    async def fetchrow(self, query, *args):
        assert query == dose_emotion.FACTS_SQL
        self.facts_args = args
        if self.fail:
            raise RuntimeError("database is down")
        return self.facts

    async def fetchval(self, query, *args):
        assert query == dose_emotion.INSERT_SQL and "ON CONFLICT (session_id, intk_id) DO NOTHING" in query
        key = (args[2], args[1])
        if key in self.keys:
            return None
        self.keys.add(key)
        self.inserted.append(args)
        return len(self.inserted)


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
        self.acquired = 0

    def acquire(self):
        self.acquired += 1
        return _Acquire(self.conn)


@pytest.fixture
def pool(monkeypatch):
    pool = _Pool(_Conn())
    monkeypatch.setattr(dose_emotion, "get_pool", lambda: pool)
    return pool


def _scored_session(intk_id=11, client_type="browser"):
    _, state = _session(intk_id=intk_id, client_type=client_type)
    now = time.monotonic()
    state.last_event = (now - 4.0, now - 2.0)
    for offset, winner, occluded in ((-5.0, "happy", False), (-4.5, "happy", False), (-3.0, "angry", True),
                                     (-1.0, "happy", False)):
        _add(state, now + offset, winner, occluded)
    return state


def test_finalize_writes_once_per_session_and_dose(pool):
    state = _scored_session()

    async def scenario():
        assert await dose_emotion.finalize(state, "resolved") is True
        assert await dose_emotion.finalize(state, "session_end") is False      # done: no second write
        state.dose_emotion_done = False                                        # even forced: ON CONFLICT
        assert await dose_emotion.finalize(state, "session_end") is False
    asyncio.run(scenario())
    conn = pool.conn
    assert len(conn.inserted) == 1
    args = conn.inserted[0]
    assert args[:6] == (7, 11, state.session_id, "browser", "server", "recorded")
    assert args[6:9] == ("taken", "auto", None)
    assert args[9] == state.started_at and isinstance(args[10], datetime.datetime)
    assert args[11:16] == (4, 3, 0.25, "event", 3)
    assert json.loads(args[16])["happy"] > 0.8 and args[17] == "happy"
    assert set(json.loads(args[19])) == {"before", "during", "after", "event_seconds"}
    assert json.loads(args[20])["origin"] == "event_start"
    assert conn.facts_args == (11, 7, state.started_at, state.session_id)


def test_finalize_skips_a_session_that_saw_nothing_and_resolved_nothing(pool):
    _, state = _session()
    assert asyncio.run(dose_emotion.finalize(state, "session_end")) is False
    assert pool.acquired == 0
    # Resolved with no face scored: a 'none' row says the camera had no expression data for this dose.
    _, resolved = _session()
    resolved.dose_emotion_resolved_at = datetime.datetime(2026, 10, 3, tzinfo=UTC)
    assert asyncio.run(dose_emotion.finalize(resolved, "resolved")) is True
    assert pool.conn.inserted[0][14] == "none" and pool.conn.inserted[0][10] == resolved.dose_emotion_resolved_at


def test_finalize_skips_observe_sessions(pool):
    registry = MonitorRegistry()
    state = registry.start(7, None, "Pearl", "Pearl", mode="observe")
    _add(state, time.monotonic(), "happy")
    assert asyncio.run(dose_emotion.finalize(state, "session_end")) is False and pool.acquired == 0


def test_a_database_error_is_logged_never_raised(monkeypatch, caplog):
    pool = _Pool(_Conn(fail=True))
    monkeypatch.setattr(dose_emotion, "get_pool", lambda: pool)
    state = _scored_session()
    with caplog.at_level("ERROR", logger=dose_emotion.log.name):
        assert asyncio.run(dose_emotion.finalize(state, "resolved")) is False
    assert "was not written" in caplog.text


@pytest.mark.parametrize("client_type,consents", [
    ("browser", ()),                          # core withdrawn while the session was open
    ("reachy", ("core",)),                    # robot_camera withdrawn
])
def test_nothing_is_written_once_consent_was_withdrawn(monkeypatch, caplog, client_type, consents):
    pool = _Pool(_Conn(consents=consents))
    monkeypatch.setattr(dose_emotion, "get_pool", lambda: pool)
    state = _scored_session(client_type=client_type)
    with caplog.at_level("INFO", logger=dose_emotion.log.name):
        assert asyncio.run(dose_emotion.finalize(state, "session_end")) is False
    assert not pool.conn.inserted and pool.conn.facts_args is None and state.dose_emotion_done
    assert "consent is no longer current" in caplog.text


def test_a_robot_session_with_both_consents_is_written(pool):
    state = _scored_session(client_type="reachy")
    assert asyncio.run(dose_emotion.finalize(state, "session_end")) is True
    assert pool.conn.inserted[0][3] == "reachy"


def test_finalize_writes_every_branch_and_the_fused_mood(monkeypatch):
    def heard(state):
        now = time.monotonic()
        dose_emotion.add_voice(state, now - 1.0, {"probs": {"sad": 0.2, "neutral": 0.8}, "seconds": 1.2,
                                                  "snr_db": 22.0})
        dose_emotion.add_words(state, now - 1.0, "happy")
        state.robot_mood = {"top": "neutral", "confidence": 0.5, "samples": 1, "fused_samples": 0}
        return state

    pool = _Pool(_Conn(consents=("core", "robot_camera", "robot_microphone")))
    monkeypatch.setattr(dose_emotion, "get_pool", lambda: pool)
    state = heard(_scored_session(client_type="reachy"))
    assert asyncio.run(dose_emotion.finalize(state, "resolved")) is True
    mood = json.loads(pool.conn.inserted[0][21])
    assert set(mood) == {"face", "voice", "words", "robot_face", "fused"}
    # The face is the row's own result (3 clear faces around the event: unsure, so it is not fused).
    assert mood["face"]["top"] == "happy" and mood["face"]["uncertain"] is True
    assert mood["face"]["source"] == "server_face"
    assert mood["voice"]["n"] == 1 and mood["voice"]["from"] == ["server"] and mood["voice"]["snr_db"] == 22.0
    assert mood["words"]["top"] == "happy" and mood["robot_face"]["top"] == "neutral"
    assert mood["fused"] == {"label": "happy", "confidence": 0.8, "sources": ["words"]}
    text = json.dumps(mood, ensure_ascii=False)
    assert "我" not in text and "audio" not in text                     # labels and numbers only
    # Without the robot's microphone consent the voice and the words are left out; the face stays.
    pool = _Pool(_Conn())
    monkeypatch.setattr(dose_emotion, "get_pool", lambda: pool)
    state = heard(_scored_session(client_type="reachy"))
    assert asyncio.run(dose_emotion.finalize(state, "resolved")) is True
    mood = json.loads(pool.conn.inserted[0][21])
    assert mood["voice"] is None and mood["words"] is None and mood["face"]["top"] == "happy"
    # A session that saw no face and heard nothing stores no modalities.
    pool = _Pool(_Conn())
    monkeypatch.setattr(dose_emotion, "get_pool", lambda: pool)
    _, resolved = _session()
    resolved.dose_emotion_resolved_at = datetime.datetime(2026, 11, 16, tzinfo=UTC)
    assert asyncio.run(dose_emotion.finalize(resolved, "resolved")) is True
    assert pool.conn.inserted[0][21] is None


def test_a_swept_session_is_described_at_its_last_activity(pool):
    # A closed tab: no frame for 10 minutes, then the idle sweep ends the session.
    _, state = _session()
    idle = 600.0
    last = time.monotonic() - idle
    state.last_activity_at = last
    for offset, winner, occluded in ((-20.0, "happy", False), (-10.0, "happy", False), (-5.0, "sad", True)):
        _add(state, last + offset, winner, occluded)
    before = datetime.datetime.now(UTC)
    assert asyncio.run(dose_emotion.finalize(state, "session_end")) is True
    args = pool.conn.inserted[0]
    assert args[5] == "recorded" and args[14] == "session" and args[17] == "happy"
    resolved_at = args[10]
    assert before - datetime.timedelta(seconds=idle + 5) < resolved_at < before - datetime.timedelta(seconds=idle - 5)
    timeline = json.loads(args[20])
    assert timeline["origin"] == "resolved"
    assert [point[0] for point in timeline["points"]] == pytest.approx([-20.0, -10.0, -5.0], abs=0.05)


def test_the_log_line_names_no_expression_class(pool, caplog):
    state = _scored_session()
    with caplog.at_level("INFO", logger=dose_emotion.log.name):
        assert asyncio.run(dose_emotion.finalize(state, "resolved")) is True
    line = next(r.getMessage() for r in caplog.records if r.getMessage().startswith("dose emotion for dose"))
    assert "outcome recorded" in line and not any(label in line for label in LABELS)


def test_resolution_waits_for_the_after_window_unless_the_session_ends_first(pool, monkeypatch):
    monkeypatch.setattr(dose_emotion, "RESOLVE_FLOOR_SECONDS", 0.2)

    async def scenario():
        state = _scored_session()
        state.last_event = (time.monotonic() - 1.0, time.monotonic())     # hand just came away: wait ~5.5 s
        dose_emotion.note_resolution(state)
        timer = state.dose_emotion_timer
        assert timer is not None and state.dose_emotion_resolved_at is not None
        await asyncio.sleep(0.05)
        assert not pool.conn.inserted
        dose_emotion.finalize_soon(state, "session_end")                  # the session ends: written now
        await asyncio.sleep(0.05)
        assert timer.cancelled() and len(pool.conn.inserted) == 1
        dose_emotion.note_resolution(state)                                # nothing more to schedule
        dose_emotion.finalize_soon(state)
        await asyncio.sleep(0.05)
        assert len(pool.conn.inserted) == 1

        late = _scored_session(intk_id=12)
        late.last_event = (time.monotonic() - 20.0, time.monotonic() - 10.0)   # after-window already over
        dose_emotion.note_resolution(late)
        # Still not at once: a confirmation request notes it inside its transaction, which may not have committed.
        await asyncio.sleep(0.05)
        assert len(pool.conn.inserted) == 1
        await asyncio.sleep(0.3)
        assert len(pool.conn.inserted) == 2 and pool.conn.inserted[1][1] == 12
    asyncio.run(scenario())


def test_the_resolve_floor_outlasts_a_request_commit():
    assert dose_emotion.RESOLVE_FLOOR_SECONDS >= 1.0


def test_session_end_flush_makes_emotion_available_before_immediate_chat(pool):
    async def scenario():
        state = _scored_session()
        dose_emotion.note_resolution(state)
        dose_emotion.finalize_soon(state, "session_end")
        await dose_emotion.flush(state)
        assert len(pool.conn.inserted) == 1
        assert dose_emotion.pending_results(state.u_id) == []
    asyncio.run(scenario())


def test_slow_result_stays_available_to_chat_after_flush_timeout_and_finishes_in_background(pool, monkeypatch):
    async def scenario():
        gate = asyncio.Event()
        entered = asyncio.Event()
        insert = pool.conn.fetchval

        async def delayed_insert(query, *args):
            entered.set()
            await gate.wait()
            return await insert(query, *args)

        monkeypatch.setattr(pool.conn, "fetchval", delayed_insert)
        state = _scored_session()
        dose_emotion.finalize_soon(state)
        await entered.wait()
        await dose_emotion.flush(state, timeout=0.001)
        assert not state.dose_emotion_timer.cancelled()
        assert dose_emotion.pending_results(state.u_id) == [state]
        gate.set()
        await state.dose_emotion_timer
        assert len(pool.conn.inserted) == 1
        assert dose_emotion.pending_results(state.u_id) == []
    asyncio.run(scenario())


def test_note_resolution_without_an_event_loop_does_nothing():
    state = _scored_session()
    dose_emotion.note_resolution(state)
    dose_emotion.finalize_soon(state)
    assert state.dose_emotion_timer is None and not state.dose_emotion_done


# ── where the dose is resolved ───────────────────────────────────────────────

def test_a_camera_commit_schedules_the_result(monkeypatch):
    noted = []
    results = iter([{"event_id": "e", "status": "taken", "already_recorded": False},
                    {"event_id": "e", "status": "taken", "already_recorded": True}])

    async def commit(state, candidate, method):
        return next(results)

    monkeypatch.setattr(intake_repository, "_commit_monitored", commit)
    monkeypatch.setattr(dose_emotion, "note_resolution", noted.append)
    state = types.SimpleNamespace(u_id=7, intk_id=11, clip_enabled=False)
    asyncio.run(intake_repository.commit_monitored(state, {"event_id": "e"}, "auto"))
    asyncio.run(intake_repository.commit_monitored(state, {"event_id": "e"}, "auto"))   # a retry: nothing new
    assert noted == [state]


def test_a_confirmation_request_notes_the_live_session_of_its_dose(monkeypatch):
    from tests.test_dose_confirmation import FakeDB, create

    noted = []
    monkeypatch.setattr(dose_emotion, "note_resolution_for", lambda u_id, ids: noted.append((u_id, list(ids))))
    create(FakeDB(), intk_ids=(100,), source="patient_claim")
    assert noted == [(7, [100])]


def test_note_resolution_for_finds_the_session_and_never_raises(monkeypatch):
    registry = MonitorRegistry()
    monkeypatch.setattr(service, "registry", registry)
    noted = []
    monkeypatch.setattr(dose_emotion, "note_resolution", noted.append)
    state = registry.start(7, 100, "Pearl", "Pearl", client_type="reachy")
    dose_emotion.note_resolution_for(7, [101])
    dose_emotion.note_resolution_for(8, [100])
    dose_emotion.note_resolution_for(7, [100, 101])
    assert noted == [state]

    class _Broken:
        def get(self, *args):
            raise RuntimeError("registry broke")

    monkeypatch.setattr(registry, "sessions", _Broken())
    dose_emotion.note_resolution_for(7, [100])      # logged, not raised


class _Detector:
    """Scripted detector stages per frame: {seq: (stage, decision, event_id)}."""

    def __init__(self, script=None):
        self.script = script or {}

    async def process_frame(self, u_id, session_id, payload, result_transform=None):
        stage, decision, event_id = self.script.get(payload["frame_seq"], ("READY", "none", None))
        return {"stage": stage, "decision": decision, "event_confidence": .9, "frame_seq": payload["frame_seq"],
                "policy": {"event_id": event_id}}

    async def end_session(self, *args, **kwargs):
        return None


@pytest.fixture
def finalized(monkeypatch):
    calls = []
    monkeypatch.setattr(dose_emotion, "finalize_soon", lambda state, reason="session_end": calls.append(
        (state.session_id, reason)))
    monkeypatch.setattr(service.IntakeDetectionService, "get_instance", classmethod(lambda cls: _Detector()))
    return calls


def test_every_way_a_session_ends_writes_its_result(finalized):
    async def scenario():
        registry = MonitorRegistry()
        first = registry.start(7, 11, "Pearl", "Pearl")
        await registry.end(first)
        second = registry.start(7, 11, "Pearl", "Pearl")
        third = await registry.replace(7, 12, "Pearl", "Pearl")
        fourth = registry.start(8, 13, "Jane", "Jane")
        fourth.last_activity_at = time.monotonic() - service.IDLE_SESSION_SECONDS - 1
        assert await registry.sweep_idle() == 1
        assert fourth.ended and fourth.session_id not in registry.sessions and 8 not in registry.by_user
        assert registry.by_user[7] == third.session_id and not third.ended
        return first, second, fourth
    first, second, fourth = asyncio.run(scenario())
    assert finalized == [(first.session_id, "session_end"), (second.session_id, "replaced"),
                         (fourth.session_id, "session_end")]


def test_vision_interval_is_four_hertz_for_a_verified_patient_until_the_dose_result_is_written():
    registry = MonitorRegistry()
    dose = registry.start(7, 11, "Pearl", "Pearl", client_type="reachy")
    # Not verified: every vision call would run identity, which stays at 2 Hz.
    assert service.vision_interval(dose) == service.VISION_INTERVAL == 0.5
    _verify(dose)
    assert service.vision_interval(dose) == service.DOSE_VISION_INTERVAL == 0.25
    dose.dose_emotion_done = True
    assert service.vision_interval(dose) == 0.5
    observe = registry.start(8, None, "Jane", "Jane", mode="observe", client_type="reachy")
    _verify(observe)
    assert service.vision_interval(observe) == 0.5


def test_a_check_in_camera_scores_its_verified_patient_ten_times_a_second():
    """The chat's camera (robot app 0.18.1 streams it at 10 fps): every frame's face up to 10 a second once the
    patient is verified, for the chat's mood note; unverified it stays at 2 Hz (identity)."""
    registry = MonitorRegistry()
    chat = registry.start(9, None, "Ann", "Ann", mode="observe", client_type="reachy", checkin_search=True)
    assert service.vision_interval(chat) == service.VISION_INTERVAL
    _verify(chat)
    assert service.vision_interval(chat) == service.CHAT_VISION_INTERVAL == 0.1


# ── scoring in the session ───────────────────────────────────────────────────

class _Emotion:
    def __init__(self, winner="happy"):
        self.winner = winner
        self.calls = 0

    def predict_crop(self, crop):
        self.calls += 1
        probabilities = _probs(self.winner)
        return {"detected": True, "emotion_type": self.winner.capitalize(), "emotion_score": 0.9,
                "probabilities": probabilities, "error": None}


def _verify(state):
    state.identity_hits, state.verified_at, state.target_box = 2, time.monotonic(), [0.1, 0.1, 0.4, 0.4]


def _covered(seq):
    packet = _backend_packet(seq)
    packet["hands"] = [_hand(0.3, 0.3)]
    packet["poses"][0]["wrists"] = [[0.3, 0.32, 0.9]]
    return packet


def test_a_covered_mouth_is_scored_as_occluded_and_never_shown_live(monkeypatch, finalized):
    emotion = _Emotion("angry")
    monkeypatch.setattr(service.EmotionService, "get_instance", classmethod(lambda cls: emotion))
    monkeypatch.setattr(service.FaceRecognitionService, "get_instance", classmethod(lambda cls: _Faces()))

    async def scenario():
        registry = MonitorRegistry()
        state = registry.start(7, 11, "Pearl", "Pearl")
        _verify(state)
        await registry.landmarks(state, _covered(1))
        arrived = state.packet_times[1]
        result = await registry.vision(state, 1, _jpeg(), lambda *_: None)
        assert emotion.calls == 1 and result["emotion"] is None and result["emotion_occluded"] is True
        assert state.emotion_samples == [(arrived, _probs("angry"), True, "server")]

        emotion.winner = "happy"
        _verify(state)
        await registry.landmarks(state, _backend_packet(2))
        result = await registry.vision(state, 2, _jpeg(), lambda *_: None)
        assert result["emotion"]["emotion_type"] == "Happy" and result["emotion_occluded"] is False
        assert [sample[2] for sample in state.emotion_samples] == [True, False]
        assert state.emotion_totals["n"] == 2 and state.emotion_totals["occluded"] == 1
    asyncio.run(scenario())


def test_a_candidate_still_becomes_ready_only_on_an_uncovered_frame(monkeypatch, finalized):
    monkeypatch.setattr(service.EmotionService, "get_instance", classmethod(lambda cls: _Emotion()))
    monkeypatch.setattr(service.FaceRecognitionService, "get_instance", classmethod(lambda cls: _Faces()))

    async def scenario():
        registry = MonitorRegistry()
        state = registry.start(7, 11, "Pearl", "Pearl")
        _verify(state)
        await registry.landmarks(state, _covered(1))
        state.candidate = {"event_id": "evt", "decision": "uncertain", "confidence": .5,
                           "created_at": time.monotonic(), "frame_seq": 1, "emotion_probabilities": None,
                           "identity_distance": .2, "ready": False}
        await registry.vision(state, 1, _jpeg(), lambda *_: None)
        assert state.candidate["ready"] is False and state.emotion_samples[-1][2] is True
        await registry.landmarks(state, _backend_packet(2))
        await registry.vision(state, 2, _jpeg(), lambda *_: None)
        assert state.candidate["ready"] is True
    asyncio.run(scenario())


def test_the_event_window_restarts_after_an_abandoned_approach(monkeypatch, finalized):
    detector = _Detector({1: ("APPROACHING", "none", None), 2: ("READY", "none", None),
                          3: ("APPROACHING", "none", None), 4: ("AT_MOUTH", "none", None),
                          5: ("WITHDRAWING", "uncertain", "evt-1")})
    monkeypatch.setattr(service.IntakeDetectionService, "get_instance", classmethod(lambda cls: detector))

    async def scenario():
        registry = MonitorRegistry()
        state = registry.start(7, 11, "Pearl", "Pearl")
        _verify(state)
        await registry.landmarks(state, _backend_packet(1))
        first = state.emotion_event_start
        await registry.landmarks(state, _backend_packet(2))
        assert first is not None and state.emotion_event_start is None        # the approach came to nothing
        await registry.landmarks(state, _backend_packet(3))
        start = state.emotion_event_start
        assert start is not None and start >= first
        assert state.event_started_at == first                                 # dose_video's start is unchanged
        _add(state, start - 3.0, "sad")                                        # before this event: not the commit's
        _add(state, start + 0.001, "happy")                                    # the face during the approach
        _add(state, start + 0.002, "angry", occluded=True)                     # hand over the mouth
        await registry.landmarks(state, _backend_packet(4))
        await registry.landmarks(state, _backend_packet(5))
        candidate = state.candidate
        assert candidate["event_id"] == "evt-1"
        # The commit's emotion row, as before: the faces since this event's start, the uncovered ones only.
        assert candidate["emotion_probabilities"]["happy"] == pytest.approx(0.9)
        assert state.last_event[0] == start and state.last_event[1] >= start
        assert state.emotion_event_start is None
    asyncio.run(scenario())


def test_the_event_window_starts_when_the_detector_skips_approaching(monkeypatch, finalized):
    # READY -> AT_MOUTH in one detector frame (a hand first seen near the face, or a fast approach at 10 fps):
    # the window still starts at the event's first frame, not at the candidate.
    detector = _Detector({1: ("READY", "none", None), 2: ("AT_MOUTH", "none", None),
                          3: ("OCCLUDED", "none", None), 4: ("AT_MOUTH", "none", None),
                          5: ("COOLDOWN", "uncertain", "evt-2")})
    monkeypatch.setattr(service.IntakeDetectionService, "get_instance", classmethod(lambda cls: detector))

    async def scenario():
        registry = MonitorRegistry()
        state = registry.start(7, 11, "Pearl", "Pearl")
        _verify(state)
        await registry.landmarks(state, _backend_packet(1))
        assert state.emotion_event_start is None
        await registry.landmarks(state, _backend_packet(2))
        start = state.emotion_event_start
        assert start == state.packet_times[2]
        _add(state, start + 0.001, "angry", occluded=True)
        await asyncio.sleep(0.01)
        await registry.landmarks(state, _backend_packet(3))
        await registry.landmarks(state, _backend_packet(4))
        await registry.landmarks(state, _backend_packet(5))
        assert state.candidate["event_id"] == "evt-2"
        assert state.last_event[0] == start and state.last_event[1] - start >= 0.01
        assert state.candidate["emotion_probabilities"] is None               # only a covered face since the start
    asyncio.run(scenario())


# ── API ──────────────────────────────────────────────────────────────────────

class _RowsConn:
    def __init__(self, rows):
        self.rows = rows
        self.queries = []

    async def fetch(self, query, *args):
        self.queries.append((query, args))
        return self.rows


class _RowsPool:
    def __init__(self, conn):
        self.conn = conn

    def acquire(self):
        return _Acquire(self.conn)


def _intake_row(**extra):
    return {"intake_id": 9, "id": 9, "med_id": 4, "name": "Metformin", "medication_name": "Metformin",
            "status": "taken", "scheduled_time": datetime.datetime(2026, 10, 3, tzinfo=UTC), "previous_time": None,
            "schedule_time": None, "use_before": None, "total": 1, **extra}


def test_today_and_history_rows_carry_the_dose_emotion(monkeypatch):
    mood = {"label": "sad", "confidence": 0.8, "sources": ["face", "words"]}
    chip = json.dumps({"dominant": "happy", "score": 0.81, "occluded_share": 0.62, "basis": "event", "samples": 30,
                       "unoccluded_samples": 21, "outcome": "sent_to_family", "mood": mood})
    conn = _RowsConn([_intake_row(dose_emotion=chip), _intake_row(id=10, intake_id=10, dose_emotion=None)])
    monkeypatch.setattr(api_medications, "get_pool", lambda: _RowsPool(conn))
    monkeypatch.setattr(api_history, "get_pool", lambda: _RowsPool(conn))
    today = asyncio.run(api_medications.today_medications({"u_id": 7}, "2026-10-03"))
    assert today[0]["emotion"]["dominant"] == "happy" and today[0]["emotion"]["mostly_occluded"] is True
    assert today[0]["emotion"]["mood"] == mood
    assert today[0]["emotion"]["uncertain"] is False
    assert today[1]["emotion"] is None and "dose_emotion" not in today[0]
    query = conn.queries[0][0]
    assert "FROM dose_emotion de" in query and "dose_emotion_best.dose_emotion" in query
    assert "de.intk_id = i.intk_id AND de.u_id = i.u_id\n" in query
    assert "'not_taken', i.intake_stats NOT IN ('taken', 'pending_confirmation')" in query
    history = asyncio.run(api_history.get_intake_history({"u_id": 7}, None, None, 50, 0))
    assert history["items"][0]["emotion"]["outcome"] == "sent_to_family" and history["items"][1]["emotion"] is None
    query = conn.queries[1][0]
    assert "FROM dose_emotion de" in query
    # The page is cut before the per-dose probe, so it runs only for the rows returned.
    assert query.index("LIMIT $5 OFFSET $6") < query.index("FROM dose_emotion de")
    assert "de.intk_id = page.id AND de.u_id = $1\n" in query
    assert "'not_taken', page.status NOT IN ('taken', 'pending_confirmation')" in query


def test_the_chip_is_for_doses_taken_or_sent_on_and_stays_marked_when_family_say_not_taken():
    # "Expression while taking": never on a dose the session left pending or skipped. Since 16 Nov 2026 a dose that is
    # no longer taken or waiting (family answering 'not taken', an undo) keeps its chip, marked not_taken.
    sql = dose_emotion.chip_join("i.intk_id", "i.u_id", "i.intake_stats")
    assert "de.outcome IN ('recorded', 'taken_other', 'sent_to_family', 'patient_claim')" in sql
    assert "'not_taken', i.intake_stats NOT IN ('taken', 'pending_confirmation')" in sql
    assert "AND i.intake_stats IN" not in sql   # no longer a filter
    assert "'unresolved'" not in sql and "'skipped'" not in sql
    assert "'basis_samples', de.basis_samples" in sql


def test_rows_without_the_column_are_left_as_they_were(monkeypatch):
    conn = _RowsConn([_intake_row()])
    monkeypatch.setattr(api_history, "get_pool", lambda: _RowsPool(conn))
    history = asyncio.run(api_history.get_intake_history({"u_id": 7}, None, None, 50, 0))
    assert "emotion" not in history["items"][0]


def test_medication_emotion_list_and_detail_are_the_patients_own(monkeypatch):
    row = {"id": 1, "intk_id": 9, "med_name": "Metformin", "status": "pending_confirmation",
           "outcome": "sent_to_family", "basis": "event", "basis_samples": 2, "occluded_share": 0.3,
           "dominant": "sad", "score": 0.6, "probabilities": json.dumps(_probs("sad", 0.6)),
           "phases": json.dumps({"before": {"dominant": "sad", "n_unoccluded": 6, "score": 0.6, "occluded": False}}),
           "timeline": json.dumps({"points": []}),
           "modalities": json.dumps({"face": {"top": "sad"}, "voice": None, "words": {"n": 1, "top": "sad"},
                                     "robot_face": None,
                                     "fused": {"label": "sad", "confidence": 0.9, "sources": ["face", "words"]}})}
    conn = _RowsConn([row])
    monkeypatch.setattr(api_emotion, "get_pool", lambda: _RowsPool(conn))
    listed = asyncio.run(api_emotion.medication_emotions({"u_id": 7}, 20))
    assert listed[0]["mood"] == {"label": "sad", "confidence": 0.9, "sources": ["face", "words"]}
    assert listed[0]["modalities"]["words"] == {"n": 1, "top": "sad"} and "de.modalities" in conn.queries[-1][0]
    assert listed[0]["phases"]["before"]["dominant"] == "sad" and listed[0]["mostly_occluded"] is False
    assert listed[0]["uncertain"] is True and listed[0]["phases"]["before"]["uncertain"] is False   # 2 clear frames
    assert listed[0]["status"] == "pending_confirmation"                     # the dose's status now, beside outcome
    assert "timeline" not in listed[0]
    query, args = conn.queries[-1]
    assert "WHERE de.u_id = $1" in query and "DISTINCT ON (de.intk_id)" in query and args == (7, 20)
    detail = asyncio.run(api_emotion.medication_emotion_detail(9, {"u_id": 7}))
    assert detail["sessions"][0]["timeline"] == {"points": []}
    assert detail["sessions"][0]["modalities"]["fused"]["label"] == "sad"
    query, args = conn.queries[-1]
    assert "WHERE de.u_id = $1 AND de.intk_id = $2" in query and args == (7, 9)
    conn.rows = []
    missing = asyncio.run(api_emotion.medication_emotion_detail(9, {"u_id": 8}))
    assert missing.status_code == 404


def test_a_reading_carries_its_own_day_in_the_patients_time_zone(monkeypatch):
    # 00:10 in Taipei on 7 Dec, for a dose that was due at 23:50 on the 6th: the mood page puts it on the 7th.
    moment = datetime.datetime(2026, 12, 6, 16, 10, tzinfo=UTC)
    conn = _RowsConn([{"id": 1, "intk_id": 9, "resolved_at": moment, "dominant": "sad", "score": 0.7}])
    monkeypatch.setattr(api_emotion, "get_pool", lambda: _RowsPool(conn))
    assert asyncio.run(api_emotion.medication_emotions({"u_id": 7}, 20))[0]["day"] == "2026-12-07"
    conn.rows = [{"id": 2, "emotion_type": "Sad", "emotion_score": 0.25, "recorded_at": moment, "own": True, "intk_id": None}]
    assert asyncio.run(api_emotion.emotion_history({"u_id": 7}))[0]["day"] == "2026-12-07"


def test_a_stored_mood_says_whether_the_patient_noted_it_or_the_camera_read_it_and_for_which_dose(monkeypatch):
    conn = _RowsConn([])
    monkeypatch.setattr(api_emotion, "get_pool", lambda: _RowsPool(conn))
    asyncio.run(api_emotion.emotion_history({"u_id": 7}))
    query, args = conn.queries[-1]
    assert "e.context IS DISTINCT FROM $2) AS own" in query and "i.emot_id = e.emot_id" in query
    assert args == (7, api_emotion.CAMERA_CONTEXT)
    # the word intake_repository stores with the reading of a dose it records
    assert f"'{api_emotion.CAMERA_CONTEXT}'" in inspect.getsource(intake_repository)


def test_medication_emotion_routes_require_consent():
    from app.dependencies import get_consented_user

    paths = {route.path: route for route in api_emotion.router.routes}
    for path in ("/api/emotion/medication", "/api/emotion/medication/{intk_id}"):
        assert get_consented_user in [dep.call for dep in paths[path].dependant.dependencies]
