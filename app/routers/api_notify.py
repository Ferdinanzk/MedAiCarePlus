import asyncio
import base64
import datetime
import hashlib
import hmac
import json
import logging
import secrets
import string
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from app.config import LINE_CHANNEL_SECRET
from app.dependencies import get_consented_user
from app.services.line_service import LineService, verification_success_text
from app.services import dose_confirmation, dose_safety, dose_video, line_pause, line_photo, outbox
from app.database import get_pool
from app.services import robot_timings
from pydantic import BaseModel, Field, StrictInt
from typing import Optional


class NotificationSettingsPayload(BaseModel):
    remind_before_minutes: int
    remind_after_minutes: int
    remind_after_retries: int
    notify_family_on_missed: bool
    notify_family_on_bad_mood: bool
    notify_family_on_taken: bool = True
    # Overdose protection (services/dose_safety.py), on by default. Left out (an older client): the stored value is
    # kept, so a save never turns it back on or off by accident; a new settings row starts on.
    overdose_protection: Optional[bool] = None
    # Older dashboards omit these: retain the patient's saved timings.
    medicine_search_seconds: StrictInt | None = Field(default=None, ge=10, le=300)
    medicine_retry_seconds: StrictInt | None = Field(default=None, ge=5, le=600)
    chat_rest_seconds: StrictInt | None = Field(default=None, ge=30, le=3600)


log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/notify", tags=["notify-api"])

# Separate router so LINE can POST to /line/webhook (the URL set in LINE Developer Console)
line_router = APIRouter(prefix="/line", tags=["line-webhook"])


def _usable_reply_token(event: dict) -> str | None:
    """A reply lands in the chat the event came from: use the token only in a one-to-one chat, so an answer
    typed or pressed in a group or room is never shown to the whole group (it goes by push instead)."""
    if (event.get("source") or {}).get("type") != "user":
        return None
    return event.get("replyToken")


def _generate_code(length: int = 8) -> str:
    alphabet = string.ascii_uppercase + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(length))


class GenerateCodePayload(BaseModel):
    contact_id: int


@router.post("/generate-code")
async def generate_verification_code(
    payload: GenerateCodePayload,
    user: dict = Depends(get_consented_user),
):
    """Generate a verification code for one of the user's family contacts (JSON body: {"contact_id": n})."""
    code = _generate_code()
    pool = get_pool()
    async with pool.acquire() as conn:
        updated = await conn.fetchval(
            "UPDATE family_contacts SET verification_code = $1, verified = FALSE WHERE id = $2 AND u_id = $3 "
            "RETURNING id",
            code, payload.contact_id, user["u_id"],
        )
    if updated is None:
        return JSONResponse({"detail": "Contact not found"}, status_code=404)
    return {"code": code}


@router.post("/webhook/line")
async def line_webhook(request: Request):
    """
    Handle incoming messages from LINE bot.
    Caregivers send verification codes here to link their LINE user_id.
    """
    received_at = datetime.datetime.now(datetime.timezone.utc)   # when we got it, never LINE's event timestamp
    raw_body = await request.body()

    # Verify X-Line-Signature before processing any events
    if not LINE_CHANNEL_SECRET:
        return JSONResponse({"error": "LINE channel secret not configured"}, status_code=401)
    signature = request.headers.get("X-Line-Signature", "")
    expected = base64.b64encode(
        hmac.new(LINE_CHANNEL_SECRET.encode(), raw_body, hashlib.sha256).digest()
    )
    if not hmac.compare_digest(expected, signature.encode("utf-8")):
        return JSONResponse({"error": "Invalid signature"}, status_code=401)

    body = json.loads(raw_body)
    events = body.get("events", [])

    pool = get_pool()
    line_svc = LineService.get_instance()

    for event in events:
        log.info("[LINE] webhook event: %s", event.get("type"))   # the type only: never an ID or a text
        if event.get("type") == "postback":
            # A patient's Save all, Renew, Change items or Discard all under a medicine photo's list
            # (services/line_photo.py), else caregiver
            # confirmation buttons. Invalid or unauthorised postbacks
            # change nothing and get no reply (the reason is logged); replies go through the outbox.
            try:
                data = (event.get("postback") or {}).get("data", "")
                sender = (event.get("source") or {}).get("userId", "")
                token = _usable_reply_token(event)
                result = None
                async with pool.acquire() as conn:
                    if await line_photo.handle_save(conn, data, sender, token, received_at) is None:
                        result = await dose_confirmation.handle_postback(
                            conn, data, sender, token, received_at=received_at)
                if result is not None:
                    log.info("[LINE] postback applied: %s", result.get("status"))
            except Exception as exc:
                print(f"[LINE] postback handling failed: {exc}")
            continue

        if event.get("type") == "videoPlayComplete":
            # A family member watched a dose video to the end: their copy no longer needs our server.
            try:
                await dose_video.video_viewed((event.get("videoPlayComplete") or {}).get("trackingId", ""),
                                              (event.get("source") or {}).get("userId", ""))
            except Exception as exc:
                print(f"[LINE] videoPlayComplete handling failed: {exc}")
            continue

        if event.get("type") != "message":
            continue

        msg = event["message"]
        if msg.get("type") == "image":
            # A medicine photo (services/line_photo.py): checked here, read in the background.
            try:
                await line_photo.receive(event, received_at)
            except Exception as exc:
                log.warning("[LINE] photo handling failed: %s", type(exc).__name__)
            continue
        if msg.get("type") != "text":
            continue

        text = msg.get("text", "").strip().upper()
        line_user_id = event["source"].get("userId", "")
        reply_token = _usable_reply_token(event)

        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                SELECT id, u_id, name, relationship
                FROM family_contacts
                WHERE verification_code = $1
                """,
                text,
            )

            if row:
                await conn.execute(
                    """
                    UPDATE family_contacts
                    SET line_id = $1, verified = TRUE, verified_at = NOW(), verification_code = NULL
                    WHERE id = $2
                    """,
                    line_user_id, row["id"],
                )

                patient = await conn.fetchrow(
                    'SELECT name, line_id FROM "user" WHERE u_id = $1', row["u_id"]
                )
                patient_name = patient["name"] if patient else "Patient"

                if row["relationship"] == "user":
                    # 'user' role = the patient linking their OWN LINE → mirror it onto the
                    # user record so patient-facing reminders have a recipient.
                    await conn.execute(
                        'UPDATE "user" SET line_id = $1 WHERE u_id = $2',
                        line_user_id, row["u_id"],
                    )
                    paused = line_pause.state()["paused"]
                    await asyncio.to_thread(
                        line_svc.reply_text,
                        reply_token,
                        line_user_id,
                        "✅ 連結成功！\n您的 LINE 已連結，將接收您的用藥提醒。"
                        + ("（目前管理員已暫停 LINE 用藥提醒。）" if paused else "") + "\n"
                        "Your LINE is now linked to receive your medication reminders."
                        + (" (LINE medication reminders are paused by the admin right now.)" if paused else ""),
                    )
                else:
                    # Family member verified
                    await asyncio.to_thread(line_svc.reply_text, reply_token, line_user_id,
                                            verification_success_text(patient_name))
                    # Notify patient that someone successfully synced with them
                    if patient and patient.get("line_id"):
                        await asyncio.to_thread(
                            line_svc.send_sync_success_to_patient,
                            patient["line_id"],
                            row["name"],
                        )
            else:
                await asyncio.to_thread(
                    line_svc.reply_text,
                    reply_token,
                    line_user_id,
                    "驗證碼無效，請確認後重新輸入。/ Invalid verification code.",
                )

    return {"status": "ok"}


@line_router.post("/webhook")
async def line_webhook_public(request: Request):
    """LINE webhook at /line/webhook — mirrors /api/notify/webhook/line."""
    return await line_webhook(request)


@router.post("/missed-dose")
async def notify_missed_dose(
    line_id: str,
    patient_name: str,
    medication_name: str,
    scheduled_time: str,
    user: dict = Depends(get_consented_user),
):
    """Send a missed-dose alert to a family contact's LINE."""
    svc = LineService.get_instance()
    result = await asyncio.to_thread(svc.send_missed_dose_alert, line_id, patient_name, medication_name, scheduled_time)
    return result


@router.post("/emotion-alert")
async def notify_emotion_alert(
    line_id: str,
    patient_name: str,
    emotion: str,
    score: float,
    user: dict = Depends(get_consented_user),
):
    """Send a low-emotion alert to a family contact's LINE."""
    svc = LineService.get_instance()
    result = await asyncio.to_thread(svc.send_emotion_alert, line_id, patient_name, emotion, score)
    return result


@router.post("/weekly-summary")
async def notify_weekly_summary(
    line_id: str,
    patient_name: str,
    adherence: float,
    emotion_summary: str,
    user: dict = Depends(get_consented_user),
):
    """Send a weekly health summary to a family contact's LINE."""
    svc = LineService.get_instance()
    result = await asyncio.to_thread(svc.send_weekly_summary, line_id, patient_name, adherence, emotion_summary)
    return result


@router.get("/status")
async def notify_status(user: dict = Depends(get_consented_user)):
    """Check if LINE notifications are configured."""
    return {
        "configured": LineService._available,
        "channel_token_set": bool(LineService.get_instance()),
    }


@router.post("/manual-reminder")
async def send_manual_medication_reminder(user: dict = Depends(get_consented_user)):
    """Send an immediate medication reminder to the patient and opted-in, verified family LINE contacts."""
    u_id = user.get("u_id")
    pool = get_pool()
    async with pool.acquire() as conn:
        patient = await conn.fetchrow('SELECT name, line_id FROM "user" WHERE u_id = $1', u_id)
        contacts = await conn.fetch(
            "SELECT name, line_id FROM family_contacts WHERE u_id = $1 AND verified = TRUE "
            "AND notify_missed = TRUE AND relationship <> 'user' AND line_id IS NOT NULL",
            u_id,
        )
    if not patient:
        return JSONResponse({"detail": "User not found"}, status_code=404)

    recipients: dict[str, str] = {}
    if patient["line_id"]:
        recipients[patient["line_id"]] = "patient"
    for contact in contacts:
        recipients.setdefault(contact["line_id"], "family")
    if not recipients:
        return JSONResponse({"detail": "no_linked_line"}, status_code=400)

    svc = LineService.get_instance()
    patient_name = patient["name"] or "the patient"
    results = []
    for line_id, role in recipients.items():
        if role == "family":
            message = (f"💊 服藥提醒 / Medication reminder\n"
                       f"請提醒 {patient_name} 依照排定時間服藥。若已服用，請勿重複給藥。\n"
                       f"Please remind {patient_name} to take the scheduled medicine. "
                       "Do not give an extra dose if it was already taken.")
        else:
            message = ("💊 服藥提醒 / Medication reminder\n"
                       "請依照處方與排定時間服藥；若已服用，請勿重複服用。\n"
                       "Please follow your prescription and scheduled time. "
                       "Do not take an extra dose if you already took it.")
        results.append(await asyncio.to_thread(svc.send_text, line_id, message, kind=line_pause.OTHER))
    sent = sum(bool(result.get("sent")) for result in results)
    if not sent:
        return JSONResponse({"detail": "LINE could not send the reminder"}, status_code=502)
    return {"sent": sent, "total": len(results)}


@router.get("/settings")
async def get_notification_settings(user: dict = Depends(get_consented_user)):
    pool = get_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            SELECT remind_before_minutes, remind_after_minutes, remind_after_retries,
                   notify_family_on_missed, notify_family_on_bad_mood, notify_family_on_taken,
                   overdose_protection, medicine_search_seconds, medicine_retry_seconds, chat_rest_seconds, updated_at
            FROM notification_settings
            WHERE u_id = $1
            """,
            user["u_id"]
        )
        if not row:
            # Insert default settings
            await conn.execute(
                "INSERT INTO notification_settings (u_id) VALUES ($1) ON CONFLICT (u_id) DO NOTHING",
                user["u_id"]
            )
            row = {
                "remind_before_minutes": 5,
                "remind_after_minutes": 10,
                "remind_after_retries": 3,
                "notify_family_on_missed": True,
                "notify_family_on_bad_mood": True,
                "notify_family_on_taken": True,
                "overdose_protection": True,
            }
        timings = await robot_timings.read(conn, user["u_id"], ensure=True)
        return {**dict(row), **timings, "timing_status": await robot_timings.status(conn, user["u_id"], timings)}


@router.post("/settings")
@router.put("/settings")
async def update_notification_settings(payload: NotificationSettingsPayload, user: dict = Depends(get_consented_user)):
    """Save the settings. Turning overdose protection off is recorded and told to family on LINE
    (dose_safety.notify_protection_off), in the same transaction; turning it on again sends nothing."""
    pool = get_pool()
    async with pool.acquire() as conn, conn.transaction():
        was_on = await conn.fetchval(
            "SELECT overdose_protection FROM notification_settings WHERE u_id = $1 FOR UPDATE", user["u_id"])
        was_on = True if was_on is None else bool(was_on)
        protection = was_on if payload.overdose_protection is None else payload.overdose_protection
        await conn.execute(
            """
            INSERT INTO notification_settings (u_id, remind_before_minutes, remind_after_minutes,
                                                remind_after_retries, notify_family_on_missed,
                                                notify_family_on_bad_mood, notify_family_on_taken,
                                                overdose_protection, medicine_search_seconds,
                                                medicine_retry_seconds, chat_rest_seconds)
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8, COALESCE($9, 30), COALESCE($10, 10), COALESCE($11, 600))
            ON CONFLICT (u_id) DO UPDATE SET
                remind_before_minutes = EXCLUDED.remind_before_minutes,
                remind_after_minutes = EXCLUDED.remind_after_minutes,
                remind_after_retries = EXCLUDED.remind_after_retries,
                notify_family_on_missed = EXCLUDED.notify_family_on_missed,
                notify_family_on_bad_mood = EXCLUDED.notify_family_on_bad_mood,
                notify_family_on_taken = EXCLUDED.notify_family_on_taken,
                overdose_protection = EXCLUDED.overdose_protection,
                medicine_search_seconds = COALESCE($9, notification_settings.medicine_search_seconds),
                medicine_retry_seconds = COALESCE($10, notification_settings.medicine_retry_seconds),
                chat_rest_seconds = COALESCE($11, notification_settings.chat_rest_seconds),
                updated_at = CASE WHEN
                    ($9 IS NOT NULL AND $9 IS DISTINCT FROM notification_settings.medicine_search_seconds) OR
                    ($10 IS NOT NULL AND $10 IS DISTINCT FROM notification_settings.medicine_retry_seconds) OR
                    ($11 IS NOT NULL AND $11 IS DISTINCT FROM notification_settings.chat_rest_seconds)
                    THEN clock_timestamp() ELSE notification_settings.updated_at END
            """,
            user["u_id"], payload.remind_before_minutes, payload.remind_after_minutes,
            payload.remind_after_retries, payload.notify_family_on_missed, payload.notify_family_on_bad_mood,
            payload.notify_family_on_taken, protection, payload.medicine_search_seconds,
            payload.medicine_retry_seconds, payload.chat_rest_seconds
        )
        notified = await dose_safety.notify_protection_off(conn, user["u_id"]) if was_on and not protection else 0
    if notified:
        outbox.wake()
    return {"success": True, "overdose_protection": protection}


@router.get("/list")
async def list_notifications(category: Optional[str] = None, user: dict = Depends(get_consented_user)):
    pool = get_pool()
    async with pool.acquire() as conn:
        if category:
            rows = await conn.fetch(
                """
                SELECT id, category, type, message, created_at
                FROM notification
                WHERE u_id = $1 AND category = $2
                ORDER BY created_at DESC LIMIT 100
                """,
                user["u_id"], category
            )
        else:
            rows = await conn.fetch(
                """
                SELECT id, category, type, message, created_at
                FROM notification
                WHERE u_id = $1
                ORDER BY created_at DESC LIMIT 100
                """,
                user["u_id"]
            )
    return [dict(r) for r in rows]
