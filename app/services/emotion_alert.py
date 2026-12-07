"""Emotion alert policy shared by face readings and sad check-ins."""

from datetime import datetime, timedelta, timezone

from app.services import outbox

EMOTION_ALERT_GAP = timedelta(hours=2)


async def send(conn, u_id: int, *, text: str, dedupe_prefix: str, notification_text: str,
               contact_notification: bool = False, patient_line_id: str | None = None,
               patient_text: str = "", patient_notification_text: str = "") -> int:
    """Queue alerts in the caller's transaction; return the number of family rows queued.

    Face alerts retain their LINE-ID keys and per-contact audit text (contact_notification).
    The optional patient copy keeps the face job's behavior, independent of the family setting.
    """
    await conn.fetchval('SELECT u_id FROM "user" WHERE u_id = $1 FOR UPDATE', u_id)
    recent = await conn.fetchval(
        "SELECT EXISTS (SELECT 1 FROM notification_outbox WHERE u_id = $1 "
        "AND kind = 'emotion_alert' AND created_at >= $2 AND status <> 'cancelled')",
        u_id, datetime.now(timezone.utc) - EMOTION_ALERT_GAP)
    if recent:
        return 0
    enabled = await conn.fetchval(
        "SELECT notify_family_on_bad_mood FROM notification_settings WHERE u_id = $1", u_id)
    queued = 0
    if enabled is not False:   # both callers historically enable alerts when settings are absent
        contacts = []
        queued = await outbox.enqueue_to_contacts(
            conn, u_id, kind="emotion_alert", priority=2, messages=[{"type": "text", "text": text}],
            dedupe_prefix=dedupe_prefix, contact_flag="notify_emotion",
            dedupe_by_line_id=contact_notification, queued_contacts=contacts if contact_notification else None)
        if contact_notification:
            for contact in contacts:
                await conn.execute(
                    "INSERT INTO notification (u_id, category, type, message) VALUES ($1, 'family', 'emotion_alert', $2)",
                    u_id, notification_text.format(name=contact["name"]))
        if queued and not contact_notification:
            await conn.execute(
                "INSERT INTO notification (u_id, category, type, message) VALUES ($1, 'family', 'emotion_alert', $2)",
                u_id, notification_text.format(queued=queued))
    if patient_line_id:
        inserted = await outbox.enqueue_text(
            conn, u_id=u_id, recipient_line_id=patient_line_id, kind="emotion_alert",
            text=patient_text, dedupe_key=f"{dedupe_prefix}:{patient_line_id}")
        if inserted:
            await conn.execute(
                "INSERT INTO notification (u_id, category, type, message) VALUES ($1, 'user', 'emotion_alert', $2)",
                u_id, patient_notification_text)
    return queued
