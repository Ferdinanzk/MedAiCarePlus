"""The dashboard's Insights area (services/insights.py, GET /api/history/insights): doses grouped by day, weekday and
time of day, clear expression readings only, and the patterns that stand out from the rest of the range."""

import asyncio
import datetime
import sys
import types
from zoneinfo import ZoneInfo

import pytest

_asyncpg_stub = types.ModuleType("asyncpg")
_asyncpg_stub.Pool = object
sys.modules.setdefault("asyncpg", _asyncpg_stub)

from app.routers import api_history
from app.services import adherence, insights

TZ = ZoneInfo("Asia/Taipei")
FIRST = datetime.date(2026, 10, 5)   # a Monday


def _dose(day: datetime.date, hour: int, status: str = "taken", mood: str | None = "neutral") -> dict:
    return {"local_time": datetime.datetime.combine(day, datetime.time(hour)), "status": status,
            "mood": mood if status == "taken" else None}


def _four_weeks(sad_wednesdays=True, missed_saturday_evenings=True) -> list[dict]:
    """Four weeks, a dose at 08:00 and one at 20:00 each day: neutral, sad on Wednesdays, Saturday evenings missed."""
    doses = []
    for offset in range(28):
        day = FIRST + datetime.timedelta(days=offset)
        mood = "sad" if sad_wednesdays and day.isoweekday() == 3 else "neutral"
        doses.append(_dose(day, 8, mood=mood))
        evening_missed = missed_saturday_evenings and day.isoweekday() == 6
        doses.append(_dose(day, 20, status="missed" if evening_missed else "taken", mood=mood))
    return doses


@pytest.mark.parametrize("hour, period", [(0, "night"), (4, "night"), (5, "morning"), (10, "morning"),
                                          (11, "midday"), (16, "midday"), (17, "evening"), (20, "evening"),
                                          (21, "night"), (23, "night")])
def test_the_time_of_day_groups_cover_every_hour(hour, period):
    assert insights.period_of(hour) == period


def _reading(dominant, score=0.7, basis="event", basis_samples=8, occluded_share=0.2):
    return {"dominant": dominant, "dominant_score": score, "basis": basis, "basis_samples": basis_samples,
            "occluded_share": occluded_share}


def test_only_clear_readings_count_and_the_rare_classes_fold_into_other():
    assert insights.mood_of(_reading("sad")) == "sad"
    assert insights.mood_of(_reading("surprise")) == "other" and insights.mood_of(_reading("angry")) == "other"
    assert insights.mood_of(_reading(None)) is None
    assert insights.mood_of(_reading("sad", occluded_share=0.6)) is None        # mouth mostly covered
    assert insights.mood_of(_reading("sad", basis="occluded_only")) is None
    assert insights.mood_of(_reading("sad", basis_samples=2)) is None           # too few faces
    assert insights.mood_of(_reading("sad", score=0.3)) is None                 # a weak top class


def test_a_sad_weekday_and_missed_saturday_evenings_stand_out():
    result = insights.build(_four_weeks(), FIRST, FIRST + datetime.timedelta(days=27))
    kinds = [(i["kind"], i.get("group"), i.get("key"), i.get("emotion")) for i in result["insights"]]
    assert kinds[0] == ("mood", "weekday", 3, "sad")
    sad = result["insights"][0]
    assert (sad["count"], sad["total"], sad["other_count"], sad["other_total"]) == (8, 8, 0, 44)
    assert ("missed", "weekday", 6, None) in kinds
    missed = next(i for i in result["insights"] if i["kind"] == "missed" and i["group"] == "weekday")
    assert (missed["count"], missed["total"], missed["other_count"], missed["other_total"]) == (4, 8, 0, 48)
    assert ("missed", "period", "evening", None) in kinds
    assert result["insights"][-1] == {"kind": "mostly", "emotion": "neutral", "count": 44, "total": 52}
    assert len(result["insights"]) <= insights.MAX_INSIGHTS


def test_the_groups_add_up_and_every_day_of_the_range_is_listed():
    last = FIRST + datetime.timedelta(days=29)   # two days past the doses: listed, empty
    result = insights.build(_four_weeks(), FIRST, last)
    assert len(result["days"]) == 30 and result["days"][-1] == {
        "day": last.isoformat(), "weekday": last.isoweekday(), "taken": 0, "missed": 0, "skipped": 0,
        "awaiting": 0, "overdue": 0, "due": 0, "adherence": None,
        "moods": {mood: 0 for mood in insights.MOODS}, "readings": 0}
    totals = result["totals"]
    assert (totals["due"], totals["taken"], totals["missed"], totals["readings"]) == (56, 52, 4, 52)
    assert totals["adherence"] == round(52 * 100 / 56, 1)
    assert sum(w["due"] for w in result["weekdays"]) == 56 and [w["weekday"] for w in result["weekdays"]] == list(range(1, 8))
    saturday = result["weekdays"][5]
    assert (saturday["due"], saturday["missed"], saturday["adherence"]) == (8, 4, 50.0)
    evening = next(p for p in result["periods"] if p["period"] == "evening")
    assert (evening["due"], evening["missed"]) == (28, 4)


def test_an_even_record_reports_no_pattern_only_the_usual_expression():
    result = insights.build(_four_weeks(sad_wednesdays=False, missed_saturday_evenings=False), FIRST,
                            FIRST + datetime.timedelta(days=27))
    assert result["insights"] == [{"kind": "mostly", "emotion": "neutral", "count": 56, "total": 56}]


def test_a_handful_of_readings_is_no_pattern():
    doses = [_dose(FIRST + datetime.timedelta(days=2), 8, mood="sad"),   # one sad Wednesday dose
             _dose(FIRST, 8), _dose(FIRST + datetime.timedelta(days=1), 8)]
    result = insights.build(doses, FIRST, FIRST + datetime.timedelta(days=6))
    assert result["insights"] == []                                     # under MIN_MOOD and MIN_READINGS


def test_fetch_uses_the_adherence_rule_and_maps_the_statuses():
    class Conn:
        async def fetch(self, query, *args):
            self.query, self.args = query, args
            local = datetime.datetime(2026, 10, 7, 8, 0)
            base = {"local_time": local, "med_name": "Trajenta"}
            return [{**base, "intk_id": 1, "intake_stats": "taken", **_reading("sad")},
                    {**base, "intk_id": 2, "intake_stats": "taken", **_reading("happy", basis_samples=2)},
                    {**base, "intk_id": 3, "intake_stats": "pending_confirmation", **_reading(None)},
                    {**base, "intk_id": 4, "intake_stats": "pending", **_reading(None)}]

    conn = Conn()
    now = datetime.datetime(2026, 10, 8, 12, tzinfo=TZ)
    doses = asyncio.run(insights.fetch(conn, 1, now - datetime.timedelta(days=30), now, now))
    assert [(d["status"], d["mood"]) for d in doses] == [("taken", "sad"), ("taken", None), ("awaiting", None),
                                                         ("overdue", None)]
    # The drill-down keeps a less reliable reading, marked; only the charts and patterns leave it out
    assert [(d["id"], d["medicine"], d["emotion"], d["unsure"]) for d in doses] == [
        (1, "Trajenta", "sad", False), (2, "Trajenta", "happy", True), (3, "Trajenta", None, False),
        (4, "Trajenta", None, False)]
    assert conn.args[4] == "Asia/Taipei" and conn.args[5] == now - adherence.GRACE
    assert "'recorded', 'taken_other', 'sent_to_family', 'patient_claim'" in conn.query


def test_every_due_dose_is_listed_for_the_drill_down():
    result = insights.build(_four_weeks(), FIRST, FIRST + datetime.timedelta(days=27))
    assert len(result["doses"]) == 56
    saturday_evening = result["doses"][2 * 5 + 1]                   # FIRST + 5 days is a Saturday; its 20:00 dose
    assert saturday_evening == {"id": None, "at": "2026-10-10T20:00", "weekday": 6, "period": "evening",
                                "medicine": None, "status": "missed", "mood": None, "emotion": None, "score": None,
                                "unsure": False}


def test_the_endpoint_covers_the_last_days_with_the_streak(monkeypatch):
    today = datetime.datetime.now(TZ).date()
    queries = []

    class Conn:
        async def fetch(self, query, *args):
            queries.append((query, args))
            if "dose_emotion" in query:
                return [{"local_time": datetime.datetime.combine(today, datetime.time(8)), "intake_stats": "taken",
                         "intk_id": 7, "med_name": "Trajenta", **_reading("neutral")}]
            return [{"day": today, "taken": 1, "missed": 0, "skipped": 0, "awaiting": 0, "overdue": 0}]

    class Pool:
        def acquire(self):
            return self

        async def __aenter__(self):
            return Conn()

        async def __aexit__(self, *exc):
            return False

    monkeypatch.setattr(api_history, "get_pool", lambda: Pool())
    result = asyncio.run(api_history.get_insights(user={"u_id": 1}, days=7))
    first = today - datetime.timedelta(days=6)
    assert (result["start"], result["end"], result["range_days"]) == (first.isoformat(), today.isoformat(), 7)
    assert queries[0][1][1] == datetime.datetime.combine(first, datetime.time.min, tzinfo=TZ)   # from local midnight
    assert result["streak_days"] == 1 and len(result["days"]) == 7
    assert result["totals"]["taken"] == 1 and result["days"][-1]["moods"]["neutral"] == 1
