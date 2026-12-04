"""Use today's dose-emotion observations in companion chat without copying them into personal facts."""

from datetime import timezone
from zoneinfo import ZoneInfo

from app import config
from app.services import consent_service, dose_emotion, schedule


TODAY_SQL = """SELECT * FROM (
    SELECT DISTINCT ON (de.intk_id) de.intk_id, de.session_id, de.client_type, de.resolved_at,
           de.basis, de.basis_samples, de.samples, de.occluded_share,
           de.dominant, de.dominant_score, de.modalities
    FROM dose_emotion de JOIN intake i ON i.intk_id = de.intk_id AND i.u_id = de.u_id
    WHERE de.u_id = $1 AND i.intake_stats IN ('taken', 'pending_confirmation')
      AND de.outcome IN ('recorded', 'taken_other', 'sent_to_family', 'patient_claim')
      AND (de.resolved_at AT TIME ZONE $3::text)::date = $2::date
      AND (de.client_type <> 'reachy' OR $4::boolean)
    ORDER BY de.intk_id, de.created_at DESC
) recent ORDER BY resolved_at DESC LIMIT 16"""
PENDING_SQL = ("SELECT intk_id FROM intake WHERE u_id = $1 AND intk_id = ANY($2::int[]) "
               "AND intake_stats IN ('taken', 'pending_confirmation')")

FEELINGS = {
    "zh-TW": {"sad": "難過", "fear": "擔心", "angry": "生氣", "happy": "開心",
              "surprise": "驚訝", "disgust": "不舒服", "neutral": "平靜"},
    "en": {"sad": "sad", "fear": "worried", "angry": "upset", "happy": "happy",
           "surprise": "surprised", "disgust": "uncomfortable", "neutral": "calm"},
}


def mood_of(row: dict, *, hear: bool) -> dict | None:
    """Reapply the dose scorer's confidence rules and the patient's current microphone consent."""
    branches = dose_emotion.parse_json(row.get("modalities")) or {}
    face = branches.get("face") or dose_emotion.face_reading(row)
    return dose_emotion.fuse_modalities(face, branches.get("voice") if hear else None,
                                       branches.get("words") if hear else None)


def render(rows: list[dict], language: str, *, hear: bool) -> str:
    language = "en" if language == "en" else "zh-TW"
    observations = []
    for row in rows:
        mood = mood_of(row, hear=hear)
        if not mood or mood.get("label") not in FEELINGS[language]:
            continue
        stamp = row["resolved_at"]
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=timezone.utc)
        clock = stamp.astimezone(ZoneInfo(config.MEDCARE_TIMEZONE)).strftime("%H:%M")
        feeling = FEELINGS[language][mood["label"]]
        observations.append(f"{clock} 服藥時看起來{feeling}" if language == "zh-TW"
                            else f"{clock}: appeared {feeling} while taking medicine")
    if not observations:
        return ""
    guidance = (
        "今天服藥時的情緒觀察（只是當時的線索，不是現在心情的定論）："
        "這項服藥後的情緒關心可以提到今天吃藥這件事。"
        "服藥後聊天時，優先溫柔關心最近一次明顯的情緒。例如難過時可以說："
        "『你今天吃藥時看起來有點難過，現在還好嗎？』開心時也可自然回應；平靜時不用刻意提起。"
        "對方已回答或話題已轉換就不要重複追問；以對方現在的話與情緒為主。不要推測是藥物造成的。"
        if language == "zh-TW" else
        "Today's medication-time emotion observations are tentative clues about that moment, not their mood now. "
        "For this post-medication emotion check-in, you may mention taking medicine today. "
        "During the chat after medicine, gently acknowledge the latest clear feeling. For sadness, you can say: "
        "'You looked a little sad while taking your medicine today. Are you okay now?' "
        "You may acknowledge happiness naturally; calm needs no special question. "
        "Do not repeat the check-in after they answer or change the subject. Their current words and mood come first. "
        "Do not assume the medicine caused the feeling.")
    return guidance + "\n<medication_mood>\n" + "\n".join(observations) + "\n</medication_mood>"


async def build_block(conn, u_id: int, language: str, today) -> str:
    from app.services import memory

    consent = await consent_service.fetch_state(conn, u_id)
    if not memory.consent_current(consent):
        return ""
    camera = consent_service.is_current(consent, "robot_camera")
    hear = consent_service.is_current(consent, "robot_microphone")
    # Capture pending sessions before the database read: a write may finish during the read. A stored copy of
    # the same session wins; a newer pending attempt replaces an earlier session's mood for that dose.
    pending = dose_emotion.pending_results(u_id)
    rows = [dict(row) for row in await conn.fetch(TODAY_SQL, u_id, today, config.MEDCARE_TIMEZONE, camera)]
    stored = {row["intk_id"]: row for row in rows}
    pending = [state for state in pending if (state.client_type != "reachy" or camera)
               and (state.intk_id not in stored
                    or (str(stored[state.intk_id]["session_id"]) != str(state.session_id)
                        and (state.dose_emotion_resolved_at or state.started_at)
                        > stored[state.intk_id]["resolved_at"]))]
    if pending:
        allowed = {row["intk_id"] for row in await conn.fetch(PENDING_SQL, u_id,
                                                             [state.intk_id for state in pending])}
        for state in pending:
            stamp = state.dose_emotion_resolved_at or schedule.current_time()
            if state.intk_id not in allowed or stamp.astimezone(ZoneInfo(config.MEDCARE_TIMEZONE)).date() != today:
                continue
            summary = dose_emotion.summarize(list(state.emotion_samples), dict(state.emotion_totals),
                                             state.last_event, state.last_activity_at)
            branches = dose_emotion.modalities(state, dose_emotion.face_reading(summary),
                                               now=state.last_activity_at, hear=hear)
            rows = [row for row in rows if row["intk_id"] != state.intk_id]
            rows.append({**summary, "intk_id": state.intk_id, "resolved_at": stamp, "modalities": branches})
    rows.sort(key=lambda row: row["resolved_at"], reverse=True)
    return render(rows[:16], language, hear=hear)
