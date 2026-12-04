"""Medication-time feelings reach text and live companion context through their shared memory builder."""

import asyncio
import json
import sys
import types
from contextlib import asynccontextmanager
from datetime import date, datetime, timezone

import pytest

_asyncpg_stub = types.ModuleType("asyncpg")
_asyncpg_stub.Pool = object
sys.modules.setdefault("asyncpg", _asyncpg_stub)

from app import config  # noqa: E402
from app.services import dose_emotion, medication_memory, memory  # noqa: E402


TODAY = date(2026, 11, 23)


def _row(label="sad", **changes):
    return {"intk_id": 11, "session_id": "stored", "client_type": "reachy",
            "resolved_at": datetime(2026, 11, 23, 1, tzinfo=timezone.utc),
            "basis": "event", "basis_samples": 12, "samples": 16, "occluded_share": 0.25,
            "dominant": label, "dominant_score": 0.8, "modalities": None, **changes}


class _Conn:
    def __init__(self, rows=(), scopes=None, allowed=()):
        self.rows = list(rows)
        self.scopes = list(scopes if scopes is not None else (*memory.MEMORY_SCOPES,
                                                            "robot_camera", "robot_microphone"))
        self.allowed = allowed
        self.reads = []

    @asynccontextmanager
    async def transaction(self):
        yield

    async def fetch(self, query, *args):
        self.reads.append((query, args))
        if "FROM consent WHERE" in query:
            return [{"scope": scope, "granted": True, "terms_version": config.TERMS_VERSION,
                     "kind": "robot", "consent_id": 1, "created_at": None} for scope in self.scopes]
        if query == medication_memory.TODAY_SQL:
            return self.rows
        if query == medication_memory.PENDING_SQL:
            return [{"intk_id": i} for i in self.allowed]
        if query in (memory.USABLE_FACTS_SQL, memory.PERSON_HISTORY_SQL) or "count(*) AS mentions" in query:
            return []
        raise AssertionError((query, args))


@pytest.mark.parametrize("language, observation, question", [
    ("zh-TW", "09:00 服藥時看起來難過", "你今天吃藥時看起來有點難過，現在還好嗎？"),
    ("en", "09:00: appeared sad while taking medicine", "Are you okay now?"),
])
def test_each_dose_mood_reaches_shared_chat_memory_even_without_personal_facts(language, observation, question):
    conn = _Conn([_row(), _row("happy", intk_id=12)])
    block = asyncio.run(memory.build_block(conn, 7, language, None, TODAY))
    assert observation in block and question in block
    assert ("服藥時看起來開心" if language == "zh-TW" else "appeared happy while taking medicine") in block
    query, args = next(read for read in conn.reads if read[0] == medication_memory.TODAY_SQL)
    assert args == (7, TODAY, config.MEDCARE_TIMEZONE, True)
    assert "i.u_id = de.u_id" in query and "de.u_id = $1" in query
    assert "i.intake_stats IN ('taken', 'pending_confirmation')" in query
    assert "de.created_at DESC" in query and "AT TIME ZONE" in query


@pytest.mark.parametrize("changes", [
    {"basis_samples": 1}, {"dominant_score": 0.3}, {"occluded_share": 0.8},
    {"basis": "occluded_only"}, {"dominant": None, "basis": "none"},
])
def test_uncertain_or_missing_readings_do_not_become_a_sad_memory(changes):
    assert medication_memory.render([_row(**changes)], "en", hear=True) == ""


def test_microphone_withdrawal_recalculates_from_face_without_retaining_spoken_sadness():
    row = _row("happy", modalities=json.dumps({
        "words": {"top": "sad", "probabilities": {"sad": 0.8}},
        "fused": {"label": "sad", "confidence": 0.8, "sources": ["words"]}}))
    assert medication_memory.mood_of(row, hear=True)["label"] == "sad"
    assert medication_memory.mood_of(row, hear=False)["label"] == "happy"


def test_memory_withdrawal_skips_all_medication_mood_reads():
    conn = _Conn([_row()], scopes=("core", "robot_camera", "robot_microphone"))
    assert asyncio.run(medication_memory.build_block(conn, 7, "en", TODAY)) == ""
    assert not any(query == medication_memory.TODAY_SQL for query, _ in conn.reads)


def test_camera_withdrawal_excludes_robot_dose_results_in_query():
    conn = _Conn(scopes=memory.MEMORY_SCOPES)
    assert asyncio.run(medication_memory.build_block(conn, 7, "en", TODAY)) == ""
    _, args = next(read for read in conn.reads if read[0] == medication_memory.TODAY_SQL)
    assert args[-1] is False


@pytest.mark.parametrize("allowed, expected", [([11], True), ([], False)])
def test_immediate_chat_uses_pending_result_only_while_dose_is_taken_or_awaiting_family(monkeypatch, allowed, expected):
    import time

    now = time.monotonic()
    state = types.SimpleNamespace(u_id=7, intk_id=11, client_type="reachy",
                                  emotion_samples=[], emotion_totals=dose_emotion.new_totals(),
                                  last_event=None, last_activity_at=now,
                                  dose_emotion_resolved_at=datetime(2026, 11, 23, 1, tzinfo=timezone.utc))
    for i in range(12):
        dose_emotion.add_sample(state, now - 1 + i / 20, {"sad": 0.8, "neutral": 0.2}, False, "server")
    monkeypatch.setattr(dose_emotion, "_pending_results", {(7, 11): state})
    block = asyncio.run(medication_memory.build_block(_Conn(allowed=allowed), 7, "en", TODAY))
    assert ("appeared sad while taking medicine" in block) is expected
    assert dose_emotion.pending_results(8) == []


def test_persisted_row_wins_over_pending_copy_of_same_dose(monkeypatch):
    monkeypatch.setattr(dose_emotion, "_pending_results", {
        (7, 11): types.SimpleNamespace(intk_id=11, session_id="stored", client_type="reachy")})
    block = asyncio.run(medication_memory.build_block(_Conn([_row("happy")]), 7, "en", TODAY))
    assert block.count("09:00: appeared happy") == 1


def test_new_pending_attempt_replaces_earlier_same_dose_emotion(monkeypatch):
    import time

    now = time.monotonic()
    state = types.SimpleNamespace(u_id=7, intk_id=11, session_id="new", client_type="reachy",
                                  emotion_samples=[], emotion_totals=dose_emotion.new_totals(),
                                  last_event=None, last_activity_at=now,
                                  dose_emotion_resolved_at=datetime(2026, 11, 23, 2, tzinfo=timezone.utc))
    for i in range(12):
        dose_emotion.add_sample(state, now - 1 + i / 20, {"sad": 0.8, "neutral": 0.2}, False, "server")
    monkeypatch.setattr(dose_emotion, "_pending_results", {(7, 11): state})
    block = asyncio.run(medication_memory.build_block(_Conn([_row("happy")], allowed=[11]), 7, "en", TODAY))
    assert "10:00: appeared sad" in block
    assert "09:00: appeared happy" not in block


def test_unavailable_dose_mood_preserves_existing_personal_memory(monkeypatch):
    conn = _Conn()
    fetch = conn.fetch

    async def unavailable_dose_query(query, *args):
        if query == memory.USABLE_FACTS_SQL:
            return [{"memory_id": "garden", "kind": "like", "subject": "garden", "text": "喜歡種花",
                     "event_date": None, "source": "patient",
                     "created_at": datetime(2026, 11, 23, tzinfo=timezone.utc)}]
        if query == medication_memory.TODAY_SQL:
            raise RuntimeError("private database details")
        return await fetch(query, *args)

    monkeypatch.setattr(conn, "fetch", unavailable_dose_query)
    block = asyncio.run(memory.build_block(conn, 7, "zh-TW", None, TODAY))
    assert "喜歡種花" in block
    assert "medication_mood" not in block and "private database details" not in block
