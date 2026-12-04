"""Patient timings shared by the settings page, heartbeat and medicine search."""
import json
from datetime import datetime, timezone

DEFAULTS = {"medicine_search_seconds": 30, "medicine_retry_seconds": 10, "chat_rest_seconds": 600}


async def read(conn, u_id, *, ensure=False):
    query = ("SELECT medicine_search_seconds, medicine_retry_seconds, chat_rest_seconds, updated_at "
             "FROM notification_settings WHERE u_id = $1")
    row = await conn.fetchrow(query, u_id)
    if row is None and ensure:
        await conn.execute("INSERT INTO notification_settings (u_id) VALUES ($1) ON CONFLICT (u_id) DO NOTHING", u_id)
        row = await conn.fetchrow(query, u_id)
    row = dict(row) if row else {}
    return {**{key: row.get(key) if row.get(key) is not None else value for key, value in DEFAULTS.items()},
            "version": row["updated_at"].isoformat() if row.get("updated_at") else None}


async def status(conn, u_id, timings):
    device = await conn.fetchrow(
        "SELECT applied_timing_version, applied_timing_at, status_detail FROM reachy_device "
        "WHERE u_id = $1 AND revoked_at IS NULL", u_id)
    detail = (device["status_detail"] or {}) if device else {}
    if isinstance(detail, str):
        detail = json.loads(detail)
    version = timings["version"]
    if (version and device and device["applied_timing_version"] == version
            and detail.get("timings_applied_version") == version):
        return {"state": "using", "applied_at": device["applied_timing_at"]}
    # Allow a send and the next heartbeat's acknowledgement; old apps never confirm (30 Nov 2026).
    recent = version and (datetime.now(timezone.utc) - datetime.fromisoformat(version)).total_seconds() < 35
    return {"state": "pending" if recent else "unconfirmed", "applied_at": None}
