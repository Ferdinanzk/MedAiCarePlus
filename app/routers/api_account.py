"""Account export and deletion remain available without current consent."""

import io
import json
import logging
import zipfile

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import Response
from itsdangerous import BadSignature
from pydantic import BaseModel

from app.database import get_pool
from app.dependencies import get_current_user
from app.routers.api_auth import _verify_password
from app.routers import api_face
from app.services import deletion_ledger, face_vectors, session_tokens

router = APIRouter(prefix="/api/account", tags=["account"])
logger = logging.getLogger(__name__)
EXPORT_TABLES = (
    "user", "detail", "medication", "medication_supply", "intake", "emotion", "family_contacts",
    "notification_settings", "notification", "login_log", "monitor_event", "consent",
    "conversation", "conversation_turn", "patient_memory", "patient_memory_deleted",
    "dose_confirmation", "monitor_extra_event", "reachy_device", "reachy_task", "notification_outbox",
    "dose_video", "dose_video_link", "dose_emotion", "line_photo_draft", "saved_request",
)
# Tables without a u_id column, read through the row that owns them.
EXPORT_QUERIES = {
    "dose_video_link": "SELECT l.* FROM dose_video_link l JOIN dose_video v USING (video_id) WHERE v.u_id=$1",
}


def _strip_secrets(account: dict) -> None:
    """Credential-derived values stay out of the export, even hashed (a dose-video link token opens the clip), and so
    does the robot app's control key from its last heartbeat (quick fix 9: it switches the robot's microphone)."""
    for table, column in (("user", "password_hash"), ("reachy_device", "token_hash"),
                          ("dose_video_link", "token_sha256")):
        for row in account.get(table, []):
            row.pop(column, None)
    for row in account.get("notification_outbox", []):
        # A spent reply token (rows written before the dispatcher dropped it; asyncpg hands JSONB back as text).
        payload = row.get("payload")
        is_text = isinstance(payload, str)
        try:
            data = json.loads(payload) if is_text else payload
        except ValueError:
            continue
        if isinstance(data, dict) and "reply_token" in data:
            data = {key: value for key, value in data.items() if key != "reply_token"}
            row["payload"] = json.dumps(data) if is_text else data
    for row in account.get("reachy_device", []):
        text = isinstance(row.get("status_detail"), str)   # asyncpg hands JSONB back as text
        detail = json.loads(row["status_detail"]) if text else row.get("status_detail")
        if isinstance(detail, dict) and "control" in detail:
            detail = {key: value for key, value in detail.items() if key != "control"}
            row["status_detail"] = json.dumps(detail) if text else detail


class DeletePayload(BaseModel):
    password: str | None = None


@router.get("/export")
async def export_account(user: dict = Depends(get_current_user)):
    account = {}
    async with get_pool().acquire() as conn:
        async with conn.transaction(isolation="repeatable_read", readonly=True):
            for table in EXPORT_TABLES:
                query = EXPORT_QUERIES.get(table, f'SELECT * FROM "{table}" WHERE u_id=$1')
                rows = await conn.fetch(query, user["u_id"])
                account[table] = [dict(row) for row in rows]
            # Face vectors are biometric numbers: the export says only how many there are and when they were made.
            # old_model: the previous model's, kept but used for nothing (face_vectors).
            vectors = {name: await conn.fetchrow(
                "SELECT count(*) AS count, min(created_at) AS first, max(created_at) AS last "
                f"FROM {table} WHERE u_id=$1", user["u_id"])
                for name, table in (("face_vectors", "arcface_vector"), ("face_vectors_old_model", "face_vector"))}
    for name, summary in vectors.items():
        account[name] = {
            "count": summary["count"],
            "first": summary["first"].isoformat() if summary["first"] else None,
            "last": summary["last"].isoformat() if summary["last"] else None}
    if not account["user"]:
        raise HTTPException(404, "account_not_found")
    account["user"][0]["face_enrolled"] = account["face_vectors"]["count"] > 0   # now, not "at some time"
    face_label = account["user"][0].get("face_label")
    _strip_secrets(account)
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as output:
        output.writestr("account.json", json.dumps(jsonable_encoder(account), ensure_ascii=False))
        for path in deletion_ledger.gallery_files(face_label):
            output.write(path, f"face/{path.name}")
    return Response(archive.getvalue(), media_type="application/zip", headers={
        "Content-Disposition": 'attachment; filename="account.zip"',
        "Cache-Control": "no-store",
    })


@router.post("/delete")
async def delete_account(payload: DeletePayload, request: Request,
                         user: dict = Depends(get_current_user)):
    u_id = user["u_id"]
    async with get_pool().acquire() as conn:
        async with conn.transaction():
            row = await conn.fetchrow(
                'SELECT password_hash, face_label FROM "user" WHERE u_id=$1 FOR UPDATE', u_id)
            if not row:
                raise HTTPException(404, "account_not_found")
            if row["password_hash"]:
                authenticated = bool(payload.password) and _verify_password(
                    payload.password, row["password_hash"])
            else:
                scheme, _, token = request.headers.get("Authorization", "").partition(" ")
                authenticated = False
                if scheme.lower() == "bearer" and token:
                    try:
                        data = session_tokens.load(token, max_age=600)
                        authenticated = isinstance(data, dict) and data.get("u_id") == u_id
                    except BadSignature:
                        pass
            if not authenticated:
                raise HTTPException(401, "reauth_required")
            face_label = row["face_label"]
            await deletion_ledger.record(conn, "account", u_id, face_label)
            # Every user FK in sql/init.sql has ON DELETE CASCADE.
            await conn.execute('DELETE FROM "user" WHERE u_id=$1', u_id)

    try:
        deletion_ledger.delete_gallery_files(face_label)
    except Exception:
        logger.exception("Account %s deleted; gallery cleanup failed", u_id)
    deletion_ledger.append_host_file("account", u_id, face_label)
    try:
        deletion_ledger.refresh_gallery(face_label)
    except Exception:
        logger.exception("Account %s deleted; gallery refresh failed", u_id)
    # A registration reload that read its rows before this deletion committed could have put the identity back.
    # Under the registration lock, so such a reload has finished before this one reads the rows.
    try:
        async with api_face._enroll_lock:
            await face_vectors.reload()
    except Exception as exc:
        logger.warning("Account %s deleted; face gallery reload failed (%s)", u_id, type(exc).__name__)
    return {"deleted": True}
