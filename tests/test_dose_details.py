"""The "Taken" details of one dose (GET /api/history/intakes/{id}): how it was recorded, the AI's estimate, family's
answers, the expression before / during / after, and the clips sent to family."""

import asyncio
import datetime
import decimal
import json
import sys
import types

import pytest

_asyncpg_stub = types.ModuleType("asyncpg")
_asyncpg_stub.Pool = object
sys.modules.setdefault("asyncpg", _asyncpg_stub)

from fastapi import HTTPException  # noqa: E402

from app.routers import api_history  # noqa: E402
from app.services import dose_emotion  # noqa: E402

UTC = datetime.timezone.utc
T0 = datetime.datetime(2026, 11, 16, 0, 17, tzinfo=UTC)


class _Conn:
    def __init__(self, dose, family=(), emotion=None, videos=()):
        self.answers = {api_history.DOSE_SQL: dose, api_history.FAMILY_SQL: list(family),
                        api_history.EMOTION_SQL: emotion, api_history.VIDEO_SQL: list(videos)}
        self.calls = []

    async def fetchrow(self, query, *args):
        self.calls.append((query, args))
        return self.answers[query]

    async def fetch(self, query, *args):
        self.calls.append((query, args))
        return self.answers[query]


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

    def acquire(self):
        return _Acquire(self.conn)


def _dose(**extra):
    return {"id": 949, "medication_name": "Acetal 500mg", "dosage": "500mg", "dose_form": "solid_oral",
            "units_per_dose": decimal.Decimal("1"), "pills_remaining": decimal.Decimal("27"),
            "scheduled_time": T0, "taken_at": T0 + datetime.timedelta(minutes=8), "status": "taken",
            "detection_method": "reachy_prompted", "detection_confidence": 0.88, "units_taken": None,
            "detector_score": None, **extra}


def _details(conn, intk_id=949, u_id=1):
    return asyncio.run(api_history.get_intake_details(intk_id, {"u_id": u_id}))


@pytest.fixture
def pool(monkeypatch):
    holder = {}

    def use(conn):
        holder["conn"] = conn
        monkeypatch.setattr(api_history, "get_pool", lambda: _Pool(conn))
        return conn
    return use


def test_a_robot_recorded_dose_says_how_and_what_the_ai_made_of_it(pool):
    phases = {"before": {"n": 8, "n_unoccluded": 8, "dominant": "neutral", "score": 0.7, "occluded": False},
              "during": {"n": 4, "n_unoccluded": 1, "dominant": "happy", "score": 0.6, "occluded": False},
              "after": {"n": 0, "n_unoccluded": 0, "dominant": None, "score": None, "occluded": False},
              "event_seconds": 12.0}
    emotion = {"dominant": "neutral", "score": 0.66, "occluded_share": 0.2, "basis": "event", "basis_samples": 13,
               "samples": 40, "unoccluded_samples": 30, "outcome": "recorded", "phases": json.dumps(phases)}
    video = {"source": "reachy", "created_at": T0, "sent_at": T0, "links": 2, "watched_by": ["Mom"]}
    conn = pool(_Conn(_dose(), emotion=emotion, videos=[video]))
    out = _details(conn)
    assert out["recorded"]["method_en"] == "Reachy's camera" and out["recorded"]["ai_en"] == "88% (high)"
    assert out["recorded"]["scored"] is True and out["recorded"]["footnote_en"].startswith("(The AI sees")
    assert out["units_per_dose"] == 1.0 and out["pills_remaining"] == 27.0 and out["units_taken"] is None
    assert out["family"] == [] and out["label_check"] is None
    assert out["emotion"]["dominant"] == "neutral" and out["emotion"]["not_taken"] is False
    assert out["emotion"]["phases"]["during"]["uncertain"] is True     # one clear face only
    assert out["videos"] == [{"source": "reachy", "created_at": T0, "sent": True, "watched_by": ["Mom"]}]


def test_a_dose_family_confirmed_names_who_and_lists_every_request(pool):
    evidence = {"camera": "no_event", "said_done": True,
                "verification": {"result": "match", "expected_medication": "Acetal", "names_read": ["Acetal"]}}
    family = [
        {"created_at": T0, "source": "auto_record_off", "resolution": "denied", "resolved_at": T0, "evidence": None,
         "resolved_by": "Mom"},
        {"created_at": T0 + datetime.timedelta(minutes=10), "source": "patient_claim", "resolution": "confirmed",
         "resolved_at": T0 + datetime.timedelta(minutes=19), "evidence": json.dumps(evidence), "resolved_by": "Mom"},
    ]
    conn = pool(_Conn(_dose(detection_method="caregiver_confirmed", detection_confidence=None,
                            units_taken=decimal.Decimal("1.00")), family=family))
    out = _details(conn)
    assert out["recorded"]["method_en"] == "Mom on LINE"
    assert out["recorded"]["ai_en"] == "not determined (the camera did not see the dose being taken)"
    assert out["recorded"]["notes_en"] == ["the patient said they had finished"]
    assert out["label_check"]["en"] == "the label matches the expected medicine"
    assert [(row["reason"], row["answer"], row["answered_by"]) for row in out["family"]] == [
        ("auto_record_off", "denied", "Mom"), ("patient_claim", "confirmed", "Mom")]
    assert out["units_taken"] == 1.0 and out["emotion"] is None and out["videos"] == []


def test_a_dose_not_taken_has_no_recorded_by(pool):
    conn = pool(_Conn(_dose(status="pending_confirmation", taken_at=None, detection_method=None,
                            detection_confidence=None)))
    out = _details(conn)
    assert out["recorded"] is None and out["status"] == "pending_confirmation"


def test_another_patients_dose_is_not_found_and_every_query_is_the_patients_own(pool):
    conn = pool(_Conn(None))
    with pytest.raises(HTTPException) as caught:
        _details(conn, intk_id=5, u_id=7)
    assert caught.value.status_code == 404
    assert conn.calls == [(api_history.DOSE_SQL, (5, 7))]
    assert "i.u_id = $2 AND m.u_id = $2" in api_history.DOSE_SQL
    for query in (api_history.FAMILY_SQL, api_history.VIDEO_SQL):
        assert "u_id = $2 AND $1 = ANY(" in query
    assert "de.intk_id = $1 AND de.u_id = $2" in api_history.EMOTION_SQL


def test_the_details_carry_the_mood_from_face_voice_and_words(pool):
    fused = {"label": "sad", "confidence": 0.72, "sources": ["face", "voice", "words"]}
    modalities = {"face": {"top": "sad", "confidence": 0.6}, "voice": {"n": 2, "top": "sad"},
                  "words": {"n": 1, "top": "sad"}, "robot_face": None, "fused": fused}
    emotion = {"dominant": "sad", "score": 0.6, "occluded_share": 0.1, "basis": "session", "basis_samples": 12,
               "samples": 20, "unoccluded_samples": 18, "outcome": "patient_claim", "phases": None,
               "modalities": json.dumps(modalities)}
    out = _details(pool(_Conn(_dose(status="pending_confirmation"), emotion=emotion)))
    assert out["emotion"]["mood"] == fused and "modalities" not in out["emotion"]
    assert "de.modalities" in api_history.EMOTION_SQL
    # A result written before the column existed has no mood.
    out = _details(pool(_Conn(_dose(), emotion={**emotion, "modalities": None})))
    assert out["emotion"]["mood"] is None and out["emotion"]["dominant"] == "sad"


def test_the_mood_shown_is_the_same_result_the_rows_chip_picks(pool):
    # The details and the row's chip must never disagree: same outcomes, same order.
    conn = pool(_Conn(_dose()))
    _details(conn)
    emotion_call = next(args for query, args in conn.calls if query == api_history.EMOTION_SQL)
    assert emotion_call == (949, 1, ["recorded", "taken_other", "sent_to_family", "patient_claim"])
    assert "de.outcome = ANY($3::text[])" in api_history.EMOTION_SQL
    assert "ORDER BY (de.basis = 'none'), de.created_at DESC" in api_history.EMOTION_SQL
    assert "ORDER BY (de.basis = 'none'), de.created_at DESC" in dose_emotion.CHIP_SQL
