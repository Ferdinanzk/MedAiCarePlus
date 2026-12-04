import datetime
from typing import Optional
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query
from app.config import MEDCARE_TIMEZONE
from app.dependencies import get_consented_user
from app.database import get_pool
from app.jobs.taken_confirmation_job import assessment
from app.services import adherence, dose_emotion, dose_report, insights

router = APIRouter(prefix="/api/history", tags=["history-api"])
_TZ = ZoneInfo(MEDCARE_TIMEZONE)
DEFAULT_SUMMARY_DAYS = 30
INSIGHT_DAYS = (7, 180)   # the range the Insights area may ask for, in days back from today


async def _get_u_id(user: dict) -> int | None:
    if "u_id" in user:
        return user["u_id"]
    pool = get_pool()
    async with pool.acquire() as conn:
        return await conn.fetchval(
            'SELECT u_id FROM "user" WHERE supabase_id = $1 AND user_active = TRUE',
            user.get("sub"),
        )


def _local_midnight(day: datetime.date) -> datetime.datetime:
    return datetime.datetime.combine(day, datetime.time.min, tzinfo=_TZ)


def _range(start: Optional[datetime.date], end: Optional[datetime.date], today: datetime.date,
           default_days: int | None) -> tuple[datetime.datetime | None, datetime.datetime | None]:
    """[start 00:00, end+1 00:00) in local time; end defaults to today, start to default_days back (or open)."""
    end = end or today
    if start is None and default_days is not None:
        start = end - datetime.timedelta(days=default_days - 1)
    if start is not None and start > end:
        raise HTTPException(status_code=422, detail="start must not be after end")
    return (_local_midnight(start) if start else None), _local_midnight(end + datetime.timedelta(days=1))


@router.get("/intakes")
async def get_intake_history(
    user: dict = Depends(get_consented_user),
    start: Optional[datetime.date] = None,
    end: Optional[datetime.date] = None,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
):
    """Past doses only (scheduled up to now), newest first, paged; upcoming doses are /upcoming."""
    u_id = await _get_u_id(user)
    if not u_id:
        raise HTTPException(status_code=401, detail="User not found")
    now = datetime.datetime.now(_TZ)
    range_start, range_end = _range(start, end, now.date(), None)
    pool = get_pool()
    async with pool.acquire() as conn:
        # The page is cut first, then each of its doses gets its emotion summary: the lateral probe runs for the
        # rows returned, not for the whole history the total counts.
        rows = await conn.fetch(
            f"""
            SELECT page.*, dose_emotion_best.dose_emotion
            FROM (
                SELECT i.intk_id AS id,
                       m.med_name AS medication_name,
                       m.dosage,
                       i.intake_time_stamp AS scheduled_time,
                       i.actual_intake_time AS taken_at,
                       i.intake_stats AS status,
                       i.detection_confidence,
                       i.detection_method,
                       COUNT(*) OVER () AS total
                FROM intake i
                JOIN medication m ON m.med_id = i.med_id
                WHERE m.u_id = $1
                  AND i.intake_time_stamp <= $2
                  AND ($3::timestamptz IS NULL OR i.intake_time_stamp >= $3)
                  AND i.intake_time_stamp < $4
                ORDER BY i.intake_time_stamp DESC, i.intk_id DESC
                LIMIT $5 OFFSET $6
            ) page
            {dose_emotion.chip_join('page.id', '$1', 'page.status')}
            ORDER BY page.scheduled_time DESC, page.id DESC
            """,
            u_id, now, range_start, range_end, limit, offset,
        )
    items = [{key: value for key, value in dict(r).items() if key != "total"} for r in rows]
    for item in items:
        if "dose_emotion" in item:
            # Facial expression while this dose was taken (a camera session's result), or None.
            item["emotion"] = dose_emotion.chip(item.pop("dose_emotion"))
    total = int(rows[0]["total"]) if rows else 0
    if not rows and offset:
        # Past the last page: report the real total so the client can step back.
        async with pool.acquire() as conn:
            total = await conn.fetchval(
                "SELECT COUNT(*) FROM intake i JOIN medication m ON m.med_id = i.med_id "
                "WHERE m.u_id = $1 AND i.intake_time_stamp <= $2 "
                "AND ($3::timestamptz IS NULL OR i.intake_time_stamp >= $3) AND i.intake_time_stamp < $4",
                u_id, now, range_start, range_end) or 0
    return {"items": items, "total": total, "limit": limit, "offset": offset,
            "has_more": offset + len(items) < total}


DOSE_SQL = """
    SELECT i.intk_id AS id, m.med_name AS medication_name, m.dosage, m.dose_form, m.units_per_dose,
           m.pills_remaining, i.intake_time_stamp AS scheduled_time, i.actual_intake_time AS taken_at,
           i.intake_stats AS status, i.detection_method, i.detection_confidence, i.units_taken, ev.detector_score
    FROM intake i
    JOIN medication m ON m.med_id = i.med_id
    LEFT JOIN LATERAL (SELECT e.detector_score FROM monitor_event e
                       WHERE e.intk_id = i.intk_id AND e.outcome = 'taken'
                       ORDER BY e.recorded_at DESC LIMIT 1) ev ON TRUE
    WHERE i.intk_id = $1 AND i.u_id = $2 AND m.u_id = $2"""

FAMILY_SQL = """
    SELECT c.created_at, c.source, c.resolution, c.resolved_at, c.evidence, fc.name AS resolved_by
    FROM dose_confirmation c
    LEFT JOIN family_contacts fc ON fc.id = c.resolved_by
    WHERE c.u_id = $2 AND $1 = ANY(c.intk_ids)
    ORDER BY c.created_at"""

# The same result the rows' chip picks (dose_emotion.CHIP_SQL): its outcomes ($3, CHIP_OUTCOMES) and its order.
EMOTION_SQL = """
    SELECT de.dominant, de.dominant_score AS score, de.occluded_share, de.basis, de.basis_samples, de.samples,
           de.unoccluded_samples, de.outcome, de.phases, de.modalities
    FROM dose_emotion de
    WHERE de.intk_id = $1 AND de.u_id = $2 AND de.outcome = ANY($3::text[])
    ORDER BY (de.basis = 'none'), de.created_at DESC
    LIMIT 1"""

VIDEO_SQL = """
    SELECT v.source, v.created_at, v.sent_at,
           COUNT(l.link_id) AS links,
           COALESCE(array_agg(fc.name ORDER BY fc.name) FILTER (WHERE l.viewed_at IS NOT NULL AND fc.name IS NOT NULL),
                    '{}') AS watched_by
    FROM dose_video v
    LEFT JOIN dose_video_link l ON l.video_id = v.video_id
    LEFT JOIN family_contacts fc ON fc.id = l.contact_id
    WHERE v.u_id = $2 AND $1 = ANY(v.intk_ids)
    GROUP BY v.video_id
    ORDER BY v.created_at"""


@router.get("/intakes/{intk_id}")
async def get_intake_details(intk_id: int, user: dict = Depends(get_consented_user)):
    """One of the patient's own doses in detail, for the page's "Taken" details: how it was recorded and the AI's
    estimate (the words family get on LINE, taken_confirmation_job.assessment), the label check, family's answers,
    the facial expression before, during and after, and the clips sent to family. 404 for anyone else's dose."""
    u_id = await _get_u_id(user)
    if not u_id:
        raise HTTPException(status_code=401, detail="User not found")
    async with get_pool().acquire() as conn:
        dose = await conn.fetchrow(DOSE_SQL, intk_id, u_id)
        if dose is None:
            raise HTTPException(status_code=404, detail="Dose not found")
        asked = await conn.fetch(FAMILY_SQL, intk_id, u_id)
        emotion = await conn.fetchrow(EMOTION_SQL, intk_id, u_id, list(dose_emotion.CHIP_OUTCOMES))
        videos = await conn.fetch(VIDEO_SQL, intk_id, u_id)

    dose = dict(dose)
    family = [{**dict(row), "evidence": dose_emotion.parse_json(row["evidence"])} for row in asked]
    recorded = None
    if dose["status"] == "taken":
        # As the LINE "taken" message words it: family's confirmation counts only for a dose family confirmed.
        confirmed = next((row for row in reversed(family) if row["resolution"] == "confirmed"), None)
        by_family = dose["detection_method"] == "caregiver_confirmed" and confirmed is not None
        recorded = assessment({**dose, "confirmed_by": confirmed["resolved_by"] if by_family else None,
                               "confirm_evidence": confirmed["evidence"] if by_family else None})
        recorded.update(footnote_zh=dose_report.FOOTNOTE_ZH, footnote_en=dose_report.FOOTNOTE_EN)
    label = None   # the newest label check (GPT-Live's verify_medication) a family request carried
    for row in reversed(family):
        evidence = row["evidence"] if isinstance(row["evidence"], dict) else {}
        label = dose_report.verification_words(evidence.get("verification"))
        if label:
            break

    emotion_out = None
    if emotion is not None:
        emotion_out = dose_emotion.chip(dict(emotion))
        emotion_out["not_taken"] = dose["status"] not in ("taken", "pending_confirmation")
        emotion_out["phases"] = dose_emotion.phase_flags(dose_emotion.parse_json(emotion_out.get("phases")))
        # The mood from the face, the voice and the words together ({label, confidence, sources}; app only)
        modalities = dose_emotion.parse_json(emotion_out.pop("modalities", None))
        emotion_out["mood"] = modalities.get("fused") if isinstance(modalities, dict) else None

    return {
        **{key: dose[key] for key in ("id", "medication_name", "dosage", "dose_form", "status", "scheduled_time",
                                      "taken_at", "detection_method")},
        "units_per_dose": _number(dose["units_per_dose"]),
        "units_taken": _number(dose["units_taken"]),
        "pills_remaining": _number(dose["pills_remaining"]),
        "recorded": recorded,
        "label_check": {"zh": label[0], "en": label[1]} if label else None,
        "family": [{"asked_at": row["created_at"], "reason": row["source"], "answer": row["resolution"],
                    "answered_at": row["resolved_at"], "answered_by": row["resolved_by"]} for row in family],
        "emotion": emotion_out,
        "videos": [{"source": row["source"], "created_at": row["created_at"],
                    "sent": row["sent_at"] is not None or int(row["links"] or 0) > 0,
                    "watched_by": list(row["watched_by"] or [])} for row in videos],
    }


def _number(value) -> float | None:
    """NUMERIC columns come back as Decimal; the page wants plain numbers."""
    return None if value is None else float(value)


@router.get("/upcoming")
async def get_upcoming(user: dict = Depends(get_consented_user), days: int = Query(7, ge=1, le=31)):
    """Scheduled doses from now on, for active medications."""
    u_id = await _get_u_id(user)
    if not u_id:
        raise HTTPException(status_code=401, detail="User not found")
    now = datetime.datetime.now(_TZ)
    async with get_pool().acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT i.intk_id AS id, m.med_id, m.med_name AS medication_name, m.dosage,
                   i.intake_time_stamp AS scheduled_time, i.intake_stats AS status
            FROM intake i
            JOIN medication m ON m.med_id = i.med_id
            WHERE m.u_id = $1 AND m.is_active = TRUE
              AND i.intake_time_stamp > $2 AND i.intake_time_stamp <= $3
            ORDER BY i.intake_time_stamp, m.med_name
            LIMIT 500
            """,
            u_id, now, now + datetime.timedelta(days=days),
        )
    return [dict(r) for r in rows]


@router.get("/summary")
async def get_summary(
    user: dict = Depends(get_consented_user),
    start: Optional[datetime.date] = None,
    end: Optional[datetime.date] = None,
):
    """Adherence over [start, end] (default: the last 30 days), per-day counts, and the current streak."""
    u_id = await _get_u_id(user)
    if not u_id:
        raise HTTPException(status_code=401, detail="User not found")
    now = datetime.datetime.now(_TZ)
    today = now.date()
    range_start, range_end = _range(start, end, today, DEFAULT_SUMMARY_DAYS)
    streak_start = _local_midnight(today - datetime.timedelta(days=adherence.STREAK_LOOKBACK_DAYS))
    async with get_pool().acquire() as conn:
        days = await adherence.daily_counts(conn, u_id, range_start, range_end, now)
        recent = await adherence.daily_counts(conn, u_id, streak_start,
                                              _local_midnight(today + datetime.timedelta(days=1)), now)
    return {
        "start": range_start.date().isoformat(),
        "end": (range_end - datetime.timedelta(days=1)).date().isoformat(),
        **adherence.totals(days),
        "streak_days": adherence.streak(recent, today),
        "days": [{**day, "day": day["day"].isoformat(),
                  "due": sum(day[s] for s in adherence.STATUSES)} for day in days],
    }


@router.get("/insights")
async def get_insights(
    user: dict = Depends(get_consented_user),
    days: int = Query(DEFAULT_SUMMARY_DAYS, ge=INSIGHT_DAYS[0], le=INSIGHT_DAYS[1]),
):
    """The dashboard's Insights area over the last `days` days, today included (services/insights.py): each day's,
    weekday's and time of day's doses by outcome with the expressions read while they were taken, the patterns that
    stand out, and the streak /summary reports."""
    u_id = await _get_u_id(user)
    if not u_id:
        raise HTTPException(status_code=401, detail="User not found")
    now = datetime.datetime.now(_TZ)
    today = now.date()
    range_start, range_end = _range(None, None, today, days)
    streak_start = _local_midnight(today - datetime.timedelta(days=adherence.STREAK_LOOKBACK_DAYS))
    async with get_pool().acquire() as conn:
        doses = await insights.fetch(conn, u_id, range_start, range_end, now)
        recent = await adherence.daily_counts(conn, u_id, streak_start, range_end, now)
    return {"start": range_start.date().isoformat(), "end": today.isoformat(), "range_days": days,
            "streak_days": adherence.streak(recent, today), **insights.build(doses, range_start.date(), today)}


@router.get("/emotions")
async def get_emotion_history(user: dict = Depends(get_consented_user)):
    u_id = await _get_u_id(user)
    if not u_id:
        raise HTTPException(status_code=401, detail="User not found")
    pool = get_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT emot_id AS id,
                   emotion_type,
                   emotion_score,
                   time_stamp AS recorded_at
            FROM emotion
            WHERE u_id = $1
            ORDER BY time_stamp DESC
            LIMIT 50
            """,
            u_id,
        )
    return [dict(r) for r in rows]
