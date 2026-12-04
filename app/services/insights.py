"""Patterns in a patient's own medication record, for the dashboard's Insights area (GET /api/history/insights).

Each due dose of the range (adherence.py's rule: scheduled in the past and resolved, or still pending more than GRACE
after its time) with its outcome and, when a camera session read the patient's face while it was taken, that reading
(dose_emotion's best result, the one the dose list's chip shows). The doses are grouped by local day, by weekday and
by time of day, and a pattern is reported only when a group clearly stands out from the rest of the range:

- mood: one expression other than neutral in at least half of a group's clear readings, at least MIN_MOOD of them, and
  at least LIFT times as often as in the other readings ("sad at 13 of 17 Wednesday doses; 3 of 98 on other days");
- missed: at least MIN_MISSED missed doses in a group, a missed share of at least MISSED_MIN_SHARE, and at least LIFT
  times the other doses' share;
- mostly: the expression most readings show, once there are MIN_READINGS of them.

A clear reading is one the chip does not mark as less reliable (dose_emotion.mostly_occluded / uncertain). Facial
expression is an automated estimate: the page words these as observations, with the chip's disclaimer, never as a
diagnosis. Nothing here sends anything; it only reads.

The result also lists every due dose (`doses`: time, weekday, time of day, medicine, outcome, the reading as the chip
shows it), so the page drills into a day, a weekday or a weekday's time of day without asking again.
"""

import datetime

from app.config import MEDCARE_TIMEZONE
from app.services import adherence, dose_emotion

# Local hour ranges [from, to) of the time-of-day groups; night wraps past midnight.
PERIODS = (("morning", 5, 11), ("midday", 11, 17), ("evening", 17, 21), ("night", 21, 5))
# The chart's expression groups: the seed-43 classes a patient shows often, the rarer ones folded into "other".
MOODS = ("neutral", "sad", "happy", "fear", "other")
FOLDED = {"angry": "other", "disgust": "other", "surprise": "other"}
MIN_READINGS = 5
MIN_MOOD = 3
MIN_MISSED = 2
MISSED_MIN_SHARE = 0.1
LIFT = 2.0
MAX_INSIGHTS = 5

DOSES_SQL = f"""
SELECT i.intk_id, m.med_name, (i.intake_time_stamp AT TIME ZONE $5) AS local_time, i.intake_stats,
       best.dominant, best.dominant_score, best.basis, best.basis_samples, best.occluded_share
FROM intake i
JOIN medication m ON m.med_id = i.med_id
LEFT JOIN LATERAL (
    SELECT de.dominant, de.dominant_score, de.basis, de.basis_samples, de.occluded_share
    FROM dose_emotion de
    WHERE de.intk_id = i.intk_id AND de.u_id = i.u_id AND i.intake_stats IN ('taken', 'pending_confirmation')
      AND de.outcome IN ({", ".join(f"'{outcome}'" for outcome in dose_emotion.CHIP_OUTCOMES)})
    ORDER BY (de.basis = 'none'), de.created_at DESC
    LIMIT 1) best ON TRUE
WHERE i.u_id = $1
  AND i.intake_time_stamp >= $2 AND i.intake_time_stamp < $3
  AND i.intake_time_stamp <= $4
  AND (i.intake_stats <> 'pending' OR i.intake_time_stamp <= $6)
ORDER BY i.intake_time_stamp
"""
STATUS = {"taken": "taken", "missed": "missed", "skipped": "skipped", "pending_confirmation": "awaiting",
          "pending": "overdue"}


def period_of(hour: int) -> str:
    for name, start, end in PERIODS:
        if (start <= hour < end) if start < end else (hour >= start or hour < end):
            return name
    return "night"


def _less_reliable(row) -> bool:
    covered = dose_emotion.mostly_occluded(row["basis"], row["occluded_share"])
    return covered or dose_emotion.uncertain(row["basis_samples"], row["dominant_score"], covered)


def mood_of(row) -> str | None:
    """The reading's expression group when it is a clear one, else None."""
    dominant = row["dominant"]
    if not dominant or _less_reliable(row):
        return None
    return FOLDED.get(dominant, dominant)


async def fetch(conn, u_id: int, start: datetime.datetime, end: datetime.datetime,
                now: datetime.datetime) -> list[dict]:
    """The due doses in [start, end) as {local_time, status, mood} plus what the drill-down lists: the dose's id,
    its medicine and its reading as the chip shows it (any reading, a less reliable one marked)."""
    rows = await conn.fetch(DOSES_SQL, u_id, start, end, now, MEDCARE_TIMEZONE, now - adherence.GRACE)
    return [{"local_time": row["local_time"], "status": STATUS.get(row["intake_stats"], "overdue"),
             "mood": mood_of(row), "id": row["intk_id"], "medicine": row["med_name"],
             "emotion": row["dominant"], "score": row["dominant_score"],
             "unsure": bool(row["dominant"]) and _less_reliable(row)} for row in rows]


def _group(doses: list[dict]) -> dict:
    counts = {status: 0 for status in adherence.STATUSES}
    moods = {mood: 0 for mood in MOODS}
    for dose in doses:
        counts[dose["status"]] += 1
        if dose["mood"]:
            moods[dose["mood"]] += 1
    due = sum(counts.values())
    return {**counts, "due": due, "adherence": round(counts["taken"] * 100 / due, 1) if due else None,
            "moods": moods, "readings": sum(moods.values())}


def _stands_out(count: int, total: int, other_count: int, other_total: int) -> float | None:
    """How many times more often than in the rest (a large number when the rest has none), or None without a rest."""
    if not total or not other_total:
        return None
    share, other_share = count / total, other_count / other_total
    return share / other_share if other_share else 1000.0


def _patterns(groups: dict, kind_of_group: str, totals: dict) -> list[tuple[float, dict]]:
    found = []
    for key, group in groups.items():
        for mood in MOODS[1:]:
            count, total = group["moods"][mood], group["readings"]
            other_count, other_total = totals["moods"][mood] - count, totals["readings"] - total
            lift = _stands_out(count, total, other_count, other_total)
            if lift is not None and count >= MIN_MOOD and count * 2 >= total and lift >= LIFT:
                found.append((lift, {"kind": "mood", "group": kind_of_group, "key": key, "emotion": mood,
                                     "count": count, "total": total, "other_count": other_count,
                                     "other_total": other_total}))
        count, total = group["missed"], group["due"]
        other_count, other_total = totals["missed"] - count, totals["due"] - total
        lift = _stands_out(count, total, other_count, other_total)
        if lift is not None and count >= MIN_MISSED and count >= MISSED_MIN_SHARE * total and lift >= LIFT:
            found.append((lift, {"kind": "missed", "group": kind_of_group, "key": key, "count": count,
                                 "total": total, "other_count": other_count, "other_total": other_total}))
    return found


def build(doses: list[dict], first: datetime.date, last: datetime.date) -> dict:
    """Totals, one entry per day of [first, last] (days without doses included, so the time axis has no gaps), per
    ISO weekday (1 = Monday), per time of day, and the patterns that stand out."""
    by_day: dict[datetime.date, list] = {}
    by_weekday: dict[int, list] = {day: [] for day in range(1, 8)}
    by_period: dict[str, list] = {name: [] for name, _, _ in PERIODS}
    for dose in doses:
        moment = dose["local_time"]
        by_day.setdefault(moment.date(), []).append(dose)
        by_weekday[moment.isoweekday()].append(dose)
        by_period[period_of(moment.hour)].append(dose)
    totals = _group(doses)
    weekdays = {day: _group(items) for day, items in by_weekday.items()}
    periods = {name: _group(items) for name, items in by_period.items()}
    found = _patterns(weekdays, "weekday", totals) + _patterns(periods, "period", totals)
    order = {"mood": 0, "missed": 1}
    found.sort(key=lambda item: (order[item[1]["kind"]], -item[0]))
    insights = [insight for _, insight in found][:MAX_INSIGHTS - 1]
    if totals["readings"] >= MIN_READINGS:
        top = max(MOODS, key=lambda mood: totals["moods"][mood])
        if totals["moods"][top] * 2 >= totals["readings"]:
            insights.append({"kind": "mostly", "emotion": top, "count": totals["moods"][top],
                             "total": totals["readings"]})
    days = []
    day = first
    while day <= last:
        days.append({"day": day.isoformat(), "weekday": day.isoweekday(), **_group(by_day.get(day, []))})
        day += datetime.timedelta(days=1)
    listed = [{"id": dose.get("id"), "at": dose["local_time"].isoformat(timespec="minutes"),
               "weekday": dose["local_time"].isoweekday(), "period": period_of(dose["local_time"].hour),
               "medicine": dose.get("medicine"), "status": dose["status"], "mood": dose["mood"],
               "emotion": dose.get("emotion"), "score": dose.get("score"), "unsure": dose.get("unsure", False)}
              for dose in doses]
    return {"totals": totals, "days": days,
            "weekdays": [{"weekday": day, **group} for day, group in weekdays.items()],
            "periods": [{"period": name, **group} for name, group in periods.items()],
            "insights": insights, "doses": listed}
