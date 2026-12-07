from datetime import datetime, timedelta, timezone
from app.database import get_pool
from app.services import emotion_alert
from app.services.line_service import emotion_alert_text


async def check_negative_emotions():
    """
    Check recent emotion logs. If Sad or Angry detected with score >= 0.6,
    send LINE alerts to family contacts with notify_emotion=TRUE.
    Run every 30 minutes via scheduler.
    """
    pool = get_pool()
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(minutes=30)

    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT DISTINCT ON (e.u_id) e.emot_id, e.u_id, e.emotion_type, e.emotion_score,
                   u.name AS patient_name, u.line_id AS patient_line_id
            FROM emotion e
            JOIN "user" u ON u.u_id = e.u_id
            WHERE e.emotion_type IN ('Sad', 'Angry')
              AND e.time_stamp >= $1
              AND e.emotion_score >= 0.6
            ORDER BY e.u_id, e.time_stamp DESC, e.emot_id DESC
            """,
            cutoff,
        )

        if not rows:
            return

        for row in rows:
            async with conn.transaction():
                await emotion_alert.send(
                    conn, row["u_id"],
                    text=emotion_alert_text(row["patient_name"], row["emotion_type"], row["emotion_score"]),
                    dedupe_prefix=f"emotion:{row['u_id']}:{row['emot_id']}",
                    notification_text=f"Emotion alert ({row['emotion_type']}) queued for family: {{name}}",
                    contact_notification=True, patient_line_id=row["patient_line_id"],
                    patient_text=(
                        f"💙 情緒提醒\n"
                        f"我們檢測到您今天的情緒較低落 ({row['emotion_type']})。\n"
                        f"請多加關注自己的身心狀況，適時休息或與家人聊聊。"
                    ),
                    patient_notification_text=f"Negative emotion alert ({row['emotion_type']}) logged for user",
                )
