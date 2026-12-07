"""Durable LINE notification queue: rows are written with the event, sent later.

Writers call enqueue inside their own transaction; app/services/outbox_dispatcher.py
delivers queued rows with retries so a crash between commit and send loses nothing.
"""

import asyncio
import datetime
import json

_wake: asyncio.Event | None = None


def _event() -> asyncio.Event:
    global _wake
    if _wake is None:
        _wake = asyncio.Event()
    return _wake


def wake() -> None:
    _event().set()


async def wait_for_wake(timeout: float) -> None:
    event = _event()
    try:
        await asyncio.wait_for(event.wait(), timeout)
    except asyncio.TimeoutError:
        pass
    event.clear()


async def enqueue(conn, *, u_id: int, recipient_line_id: str, kind: str, priority: int,
                  messages: list[dict], dedupe_key: str, recipient_contact_id: int | None = None,
                  reply_token: str | None = None, received_at: datetime.datetime | None = None) -> bool:
    payload = {"messages": messages}
    if reply_token:
        # LINE's reply token is valid about a minute and works once: the dispatcher tries it while it is fresh.
        from app.services.outbox_dispatcher import REPLY_WINDOW_SECONDS
        received_at = received_at or datetime.datetime.now(datetime.timezone.utc)
        payload["reply_token"] = reply_token
        payload["reply_until"] = (received_at + datetime.timedelta(seconds=REPLY_WINDOW_SECONDS)).isoformat()
    inserted = await conn.fetchval(
        "INSERT INTO notification_outbox (dedupe_key, u_id, recipient_contact_id, recipient_line_id, "
        "kind, priority, payload) VALUES ($1,$2,$3,$4,$5,$6,$7::jsonb) "
        "ON CONFLICT (dedupe_key) DO NOTHING RETURNING outbox_id",
        dedupe_key, u_id, recipient_contact_id, recipient_line_id, kind, priority,
        json.dumps(payload, ensure_ascii=False))
    if inserted is not None and priority == 0:
        wake()
    return inserted is not None


async def enqueue_to_contacts(conn, u_id: int, *, kind: str, priority: int, messages: list[dict],
                              dedupe_prefix: str, contact_flag: str | None,
                              dedupe_by_line_id: bool = False, queued_contacts: list | None = None) -> int:
    if contact_flag not in (None, "notify_missed", "notify_emotion", "notify_weekly", "notify_skipped"):
        raise ValueError(f"Unknown contact flag {contact_flag}")
    flag_sql = f" AND {contact_flag} = TRUE" if contact_flag else ""
    # Callers needing per-contact audit text can collect only the successfully queued contacts.
    columns = "id, line_id, name" if queued_contacts is not None else "id, line_id"
    contacts = await conn.fetch(
        f"SELECT {columns} FROM family_contacts WHERE u_id = $1 AND verified = TRUE "
        "AND line_id IS NOT NULL AND relationship IS DISTINCT FROM 'user'" + flag_sql + " ORDER BY id",
        u_id)
    count = 0
    for contact in contacts:
        if dedupe_by_line_id and not contact["line_id"]:
            continue
        suffix = contact["line_id"] if dedupe_by_line_id else contact["id"]
        inserted = await enqueue(conn, u_id=u_id, recipient_line_id=contact["line_id"], kind=kind,
                               priority=priority, messages=messages,
                               dedupe_key=f"{dedupe_prefix}:{suffix}",
                               recipient_contact_id=contact["id"])
        count += inserted
        if inserted and queued_contacts is not None:
            queued_contacts.append(contact)
    return count


async def enqueue_text(conn, *, u_id: int, recipient_line_id: str, text: str, kind: str,
                       dedupe_key: str, priority: int = 2) -> bool:
    """Queue a text unless reminders are paused now; the dispatcher checks again before sending."""
    from app.services import line_pause

    if line_pause.blocks(kind):
        return False
    return await enqueue(conn, u_id=u_id, recipient_line_id=recipient_line_id, kind=kind, priority=priority,
                         messages=[{"type": "text", "text": text}], dedupe_key=dedupe_key)
