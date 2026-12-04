from datetime import datetime, timedelta, timezone
from app.database import get_pool
from app.services import outbox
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
                # Serialize this patient's scheduler runs; after_chat uses the same outbox kind.
                await conn.fetchval('SELECT u_id FROM "user" WHERE u_id = $1 FOR UPDATE', row["u_id"])
                recent = await conn.fetchval(
                    "SELECT EXISTS (SELECT 1 FROM notification_outbox WHERE u_id = $1 "
                    "AND kind = 'emotion_alert' AND created_at >= $2 AND status <> 'cancelled')",
                    row["u_id"], now - timedelta(hours=2))
                if recent:
                    continue
                # Query the user's notification preferences
                prefs = await conn.fetchrow(
                    "SELECT notify_family_on_bad_mood FROM notification_settings WHERE u_id = $1",
                    row["u_id"]
                )
                notify_family = prefs["notify_family_on_bad_mood"] if prefs else True

                # Notify family contacts (category family)
                if notify_family:
                    family = await conn.fetch(
                        """
                        SELECT line_id, name
                        FROM family_contacts
                        WHERE u_id = $1 AND notify_emotion = TRUE AND verified = TRUE
                          AND relationship IS DISTINCT FROM 'user'
                        """,
                        row["u_id"],
                    )

                    for contact in family:
                        if contact["line_id"]:
                            queued = await outbox.enqueue_text(
                                conn, u_id=row["u_id"], recipient_line_id=contact["line_id"], kind="emotion_alert",
                                text=emotion_alert_text(row["patient_name"], row["emotion_type"], row["emotion_score"]),
                                dedupe_key=f"emotion:{row['u_id']}:{row['emot_id']}:{contact['line_id']}")
                            if not queued:
                                continue
                            await conn.execute(
                                "INSERT INTO notification (u_id, category, type, message) VALUES ($1, 'family', 'emotion_alert', $2)",
                                row["u_id"], f"Emotion alert ({row['emotion_type']}) queued for family: {contact['name']}"
                            )

                # Also notify patient themselves (category user)
                if row["patient_line_id"]:
                    queued = await outbox.enqueue_text(
                        conn, u_id=row["u_id"], recipient_line_id=row["patient_line_id"], text=(
                            f"💙 情緒提醒\n"
                            f"我們檢測到您今天的情緒較低落 ({row['emotion_type']})。\n"
                            f"請多加關注自己的身心狀況，適時休息或與家人聊聊。"
                        ),
                        kind="emotion_alert",
                        dedupe_key=f"emotion:{row['u_id']}:{row['emot_id']}:{row['patient_line_id']}",
                    )
                    if queued:
                        await conn.execute(
                            "INSERT INTO notification (u_id, category, type, message) VALUES ($1, 'user', 'emotion_alert', $2)",
                            row["u_id"], f"Negative emotion alert ({row['emotion_type']}) logged for user"
                        )
