import asyncio
import cv2
import numpy as np
from typing import Optional
from collections import defaultdict
from zoneinfo import ZoneInfo
from fastapi import APIRouter, UploadFile, File, Depends, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from app.config import MEDCARE_TIMEZONE
from app.dependencies import get_consented_user, resolve_u_id as _get_u_id
from app.database import get_pool
from app.services import dose_emotion
from app.services.emotion_service import EmotionService

router = APIRouter(prefix="/api/emotion", tags=["emotion-api"])

_TZ = ZoneInfo(MEDCARE_TIMEZONE)
# emotion.context of a reading the camera stored as it recorded a dose (intake_repository); any other row is the
# patient's own note.
CAMERA_CONTEXT = "during_ingestion"


def _day(moment) -> str | None:
    """The patient's calendar day of a reading: the mood page groups by it, whatever clock the browser has."""
    return moment.astimezone(_TZ).date().isoformat() if moment else None


class EmotionLogPayload(BaseModel):
    emotion_type: str
    emotion_score: float = 0.5
    note: str = ""
    context: Optional[str] = None


@router.post("/log")
async def log_emotion(payload: EmotionLogPayload, user: dict = Depends(get_consented_user)):
    u_id = await _get_u_id(user)
    if not u_id:
        return JSONResponse({"detail": "User not found"}, status_code=404)

    # FIX: Normalize emotion type to Title Case
    emotion_type = payload.emotion_type.capitalize() if payload.emotion_type else "Neutral"
    valid_emotions = {"Angry", "Disgust", "Fear", "Happy", "Sad", "Surprise", "Neutral"}
    if emotion_type not in valid_emotions:
        return JSONResponse(
            {"detail": f"Invalid emotion_type '{emotion_type}'. Must be one of: {valid_emotions}"},
            status_code=400
        )

    pool = get_pool()
    async with pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO emotion (u_id, emotion_type, emotion_score, note, context) VALUES ($1, $2, $3, $4, $5)",
            u_id, emotion_type, payload.emotion_score, payload.note, payload.context,
        )
    return {"success": True}


@router.get("/history")
async def emotion_history(user: dict = Depends(get_consented_user)):
    """The newest stored moods. `own`: the patient noted it, else the camera read it as it recorded the dose `intk_id`
    (null once that dose was undone); `day`: the patient's calendar day."""
    u_id = await _get_u_id(user)
    if not u_id:
        return []
    pool = get_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT e.emot_id AS id, e.emotion_type, e.emotion_score, e.time_stamp AS recorded_at,
                   (e.context IS DISTINCT FROM $2) AS own,
                   (SELECT i.intk_id FROM intake i WHERE i.emot_id = e.emot_id AND i.u_id = e.u_id LIMIT 1) AS intk_id
            FROM emotion e
            WHERE e.u_id = $1
            ORDER BY e.time_stamp DESC
            LIMIT 14
            """,
            u_id, CAMERA_CONTEXT,
        )
    return [{**dict(r), "day": _day(r["recorded_at"])} for r in rows]


_DOSE_EMOTION_COLUMNS = (
    "de.dose_emotion_id AS id, de.intk_id, m.med_name, i.intake_time_stamp AS scheduled_time, "
    "i.intake_stats AS status, de.outcome, de.client_type, de.session_started_at, de.resolved_at, de.created_at, "
    "de.dominant, de.dominant_score AS score, de.probabilities, de.occluded_share, de.basis, de.basis_samples, "
    "de.samples, de.unoccluded_samples, de.phases, de.modalities")


def _dose_emotion_row(row, timeline: bool = False) -> dict:
    """`modalities`: the face, the voice, the words and the fused mood (null before Nov 2026); `mood`: the fused one;
    `day`: the patient's calendar day the reading was made, which can be the day after the dose was due."""
    item = dict(row)
    item["day"] = _day(item.get("resolved_at"))
    for key in ("probabilities", "phases", "timeline", "modalities"):
        if key in item:
            item[key] = dose_emotion.parse_json(item[key])
    item["mood"] = item["modalities"].get("fused") if isinstance(item.get("modalities"), dict) else None
    item["mostly_occluded"] = dose_emotion.mostly_occluded(item.get("basis"), item.get("occluded_share"))
    item["uncertain"] = dose_emotion.uncertain(item.get("basis_samples"), item.get("score"), item["mostly_occluded"])
    item["phases"] = dose_emotion.phase_flags(item.get("phases"))
    if not timeline:
        item.pop("timeline", None)
    return item


@router.get("/medication")
async def medication_emotions(user: dict = Depends(get_consented_user), limit: int = Query(20, ge=1, le=100)):
    """Facial expression while medicine was taken: each dose's best camera-session result (one the session
    resolved over one it left pending, one with data over none, then the newest), newest first. `outcome` is how
    the session left the dose; `status` is the dose's status now (an undo or family's answer may have changed it)."""
    u_id = await _get_u_id(user)
    if not u_id:
        return []
    async with get_pool().acquire() as conn:
        rows = await conn.fetch(
            f"SELECT * FROM (SELECT DISTINCT ON (de.intk_id) {_DOSE_EMOTION_COLUMNS} "
            "FROM dose_emotion de JOIN intake i ON i.intk_id = de.intk_id JOIN medication m ON m.med_id = i.med_id "
            "WHERE de.u_id = $1 "
            "ORDER BY de.intk_id, (de.outcome = 'unresolved'), (de.basis = 'none'), de.created_at DESC) best "
            "ORDER BY created_at DESC LIMIT $2",
            u_id, limit)
    return [_dose_emotion_row(row) for row in rows]


@router.get("/medication/{intk_id}")
async def medication_emotion_detail(intk_id: int, user: dict = Depends(get_consented_user)):
    """Every camera session's result for one of the patient's doses, newest first, with its timeline."""
    u_id = await _get_u_id(user)
    if not u_id:
        return JSONResponse({"detail": "User not found"}, status_code=404)
    async with get_pool().acquire() as conn:
        rows = await conn.fetch(
            f"SELECT {_DOSE_EMOTION_COLUMNS}, de.scored_by, de.timeline "
            "FROM dose_emotion de JOIN intake i ON i.intk_id = de.intk_id JOIN medication m ON m.med_id = i.med_id "
            "WHERE de.u_id = $1 AND de.intk_id = $2 ORDER BY de.created_at DESC LIMIT 20",
            u_id, intk_id)
    if not rows:
        return JSONResponse({"detail": "not_found"}, status_code=404)
    return {"intk_id": intk_id, "sessions": [_dose_emotion_row(row, timeline=True) for row in rows]}


@router.post("/analyze")
async def analyze_emotion(
    file: UploadFile = File(...),
    user: dict = Depends(get_consented_user),
):
    """Upload a photo, return detected emotion and confidence scores."""
    image_bytes = await file.read()
    nparr = np.frombuffer(image_bytes, np.uint8)
    frame = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
    if frame is None:
        return JSONResponse({"detected": False, "error": "Invalid image"}, status_code=400)

    svc = EmotionService.get_instance()
    loop = asyncio.get_event_loop()
    result = await loop.run_in_executor(None, svc.predict_frame, frame)

    # FIX: Defensively normalize emotion_type to Title Case
    if result.get("emotion_type"):
        result["emotion_type"] = result["emotion_type"].capitalize()
    return result


@router.post("/analyze-batch")
async def analyze_emotion_batch(
    frames: list[UploadFile] = File(...),
    context: str = "",
    user: dict = Depends(get_consented_user),
):
    """Analyze multiple frames from a video stream, return aggregated best emotion."""
    svc = EmotionService.get_instance()
    if not EmotionService._available:
        return {"detected": False, "error": "Model not loaded", "frame_count": 0}

    all_results = []
    for file in frames:
        image_bytes = await file.read()
        nparr = np.frombuffer(image_bytes, np.uint8)
        frame = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
        if frame is None:
            continue

        loop = asyncio.get_event_loop()
        result = await loop.run_in_executor(None, svc.predict_frame, frame)
        all_results.append(result)

    # Aggregate by emotion type
    emotion_scores = defaultdict(list)
    detected_count = 0
    for r in all_results:
        if r.get("detected") and r.get("emotion_type"):
            detected_count += 1
            emotion_scores[r["emotion_type"].capitalize()].append(r["emotion_score"])

    if detected_count == 0:
        return {"detected": False, "frame_count": len(frames), "all_results": all_results, "aggregated": {}}

    # Pick emotion with highest average confidence
    best_emotion = max(
        emotion_scores.keys(),
        key=lambda e: sum(emotion_scores[e]) / len(emotion_scores[e]))
    best_score = sum(emotion_scores[best_emotion]) / len(emotion_scores[best_emotion])

    return {
        "detected": True,
        "emotion_type": best_emotion,
        "emotion_score": round(best_score, 4),
        "frame_count": len(frames),
        "all_results": all_results,
        "aggregated": {
            e: {"count": len(s), "avg": round(sum(s)/len(s), 4), "max": round(max(s), 4)}
            for e, s in emotion_scores.items()
        },
    }
