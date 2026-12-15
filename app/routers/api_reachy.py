"""Robot pairing, status and settings for the signed-in patient (public port, user auth)."""

import json
import logging
import time
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, StrictBool

from app import config
from app.database import get_pool
from app.dependencies import get_consented_user
from app.jobs.missed_dose_job import _slot_key
from app.routers import api_device
from app.services import (after_chat, consent_service, dose_confirmation, dose_safety, live_session, memory,
                          reachy_tasks, robot_control, schedule, visits, voice_lines)
from app.services.device_auth import hash_token, issue_token
from app.services.monitor_service import registry
from app.services.live_session import _in_background

router = APIRouter(prefix="/api/reachy", tags=["reachy"])
log = logging.getLogger(__name__)

ONLINE_SECONDS = 60

# Quick fix 6 (20 Oct 2026): the Reachy card's "Demo dose: Acetal 500mg" button, for testing the intake flow. The demo
# medicine is the patient's medication whose prescription_meta says {"demo": "acetal"}, made on the first press: taken
# after meals, with no dose time, so no dose is ever generated for it (each press makes its one dose).
DEMO_MEDICINE = "acetal"
DEMO_NAME = "Acetal 500mg"
DEMO_INSTRUCTIONS = "示範藥物（飯後服用），用來測試服藥流程"   # 飯後, and none of 空腹, 飯前, 餐前 (reachy_tasks.after_meal)
DEMO_SCHEDULE = {"morning": False, "noon": False, "night": False, "bedtime": False,
                 "after_meals": True, "before_meals": False, "custom_times": []}
DEMO_STOCK = Decimal(30)       # its stock when made, and when topped up
DEMO_STOCK_LOW = Decimal(10)   # topped up below this: an as-needed medicine's refill alert comes at 7 doses or fewer
DEADLOCK = "40P01"             # PostgreSQL's deadlock_detected (asyncpg's DeadlockDetectedError.sqlstate)
DEMO_LOCK_SQL = "SELECT pg_advisory_xact_lock(hashtext('reachy_demo_dose'), $1)"   # a press and an end, one at a time
# Quick fix 9: the robot app's control address from its last heartbeat (robot_control), and the volume its answer gave.
CONTROL_SQL = "SELECT status_detail FROM reachy_device WHERE device_id = $1::uuid"
MIC_VOLUME_SQL = ("UPDATE reachy_device SET status_detail = COALESCE(status_detail, '{}'::jsonb) || "
                  "jsonb_build_object('microphone_volume', $2::int) WHERE device_id = $1::uuid AND revoked_at IS NULL")
# The check-in chat 小慈 holds now (the card's End conversation, end_checkin): the patient's newest conversation still
# open whose robot visit runs, its task in progress and not expired (heartbeats keep a companion session's expiry
# ahead, reachy_tasks.extend_for_companion). A chat the robot left behind (switched off mid-chat) has neither.
RUNNING_CHAT_SQL = (
    "SELECT c.conversation_id FROM conversation c JOIN reachy_task t ON t.task_id = c.task_id "
    "WHERE c.u_id = $1 AND c.ended_at IS NULL AND t.status = 'in_progress' AND t.expires_at > NOW() "
    "ORDER BY c.started_at DESC LIMIT 1")
# As /api/device/conversations/{id}/end ends a conversation; None when another writer ended it first
END_CHAT_SQL = ("UPDATE conversation SET ended_at = NOW(), end_reason = $2, after_chat_state = 'pending' "
                "WHERE conversation_id = $1::uuid AND ended_at IS NULL RETURNING conversation_id")


class SettingsPayload(BaseModel):
    """The Reachy card's settings. A field left out (or null) keeps its value."""
    auto_record: bool | None = None
    call_name: str | None = Field(default=None, max_length=memory.CALL_NAME_MAX)   # "" = the registered name
    live_voice: bool | None = None
    # Quick fix 5: Reachy comes back 20 minutes after "not eaten yet" (reachy_tasks._queue_meal_retry). Only true or
    # false: "true", 1 and the like are a 422, so a client's slip never switches it.
    meal_retry: StrictBool | None = None
    # Quick fix 8: the robot's microphone, off while true (the robot app sets the daemon's microphone volume to 0).
    mic_muted: StrictBool | None = None
    # The attention gate (services/attention.py): GPT-Live hears only speech meant for 小慈, and 小慈 reacts a little
    # to side talk the home server hears in memory. On by default; a running live chat follows it within 10 s.
    attention: StrictBool | None = None
    # The wake call (services/wake.py, test only): the robot listens for its name while idle and a voice that says it
    # starts a chat, even with nobody in view. On by default; the robot follows it within one heartbeat (wake_call).
    wake: StrictBool | None = None


class TaskPayload(BaseModel):
    intk_id: int = Field(gt=0)


class EndChatPayload(BaseModel):
    conversation_id: uuid.UUID   # the chat the card showed (status chat_id): a press never ends a newer one


def _iso(value):
    return value.isoformat() if value is not None else None


def _detail(status_detail) -> dict:
    """The robot's last heartbeat report (reachy_device.status_detail), {} without one. asyncpg hands JSONB back as
    text."""
    if status_detail is None:
        return {}
    detail = json.loads(status_detail) if isinstance(status_detail, str) else status_detail
    return detail if isinstance(detail, dict) else {}


def _camera(status_detail) -> dict | None:
    """The robot's camera as its last heartbeat reported it, or None (robots older than 0.7.0 send none)."""
    camera = _detail(status_detail).get("camera")
    return camera if isinstance(camera, dict) else None


def _mic_volume(status_detail) -> int | None:
    """The daemon's microphone volume (0-100) as the robot's last heartbeat reported it, or None: robots older than
    0.17.1 send none, and a robot whose daemon did not answer sends null (quick fix 8)."""
    volume = _detail(status_detail).get("microphone_volume")
    return volume if isinstance(volume, int) and not isinstance(volume, bool) else None


async def _status(conn, u_id: int) -> dict:
    device = await conn.fetchrow(
        "SELECT device_id, label, auto_record, live_voice, last_seen_at, robot_reachable, landmark_fps, status_detail "
        "FROM reachy_device WHERE u_id = $1 AND revoked_at IS NULL", u_id)
    if not device:
        return {"paired": False, "demo_mode": config.REACHY_DEMO_MODE}
    task = await conn.fetchrow(
        "SELECT task_id, status, slot_time, finished_at FROM reachy_task WHERE u_id = $1 "
        "ORDER BY created_at DESC LIMIT 1", u_id)
    names = await conn.fetchrow(
        'SELECT reachy_call_name, name, reachy_meal_retry, reachy_mic_muted, reachy_attention, reachy_wake FROM "user" '
        'WHERE u_id = $1', u_id)
    stored = names["reachy_call_name"] if names else None
    last_seen = device["last_seen_at"]
    online = last_seen is not None and datetime.now(timezone.utc) - last_seen <= timedelta(seconds=ONLINE_SECONDS)
    # Family alerts (safety, confirmations, missed doses) go only to verified non-patient contacts on LINE.
    alert_contacts = await conn.fetchval(
        "SELECT COUNT(*) FROM family_contacts WHERE u_id = $1 AND verified = TRUE AND line_id IS NOT NULL "
        "AND relationship IS DISTINCT FROM 'user'", u_id)
    chat = await conn.fetchval(RUNNING_CHAT_SQL, u_id)
    return {
        "alert_contacts": int(alert_contacts or 0),
        "demo_mode": config.REACHY_DEMO_MODE,
        "paired": True, "device_id": str(device["device_id"]), "label": device["label"],
        "auto_record": bool(device["auto_record"]), "last_seen_at": _iso(last_seen), "online": online,
        # What Reachy calls the patient without a memory 'name' entry; custom: saved on this card.
        "call_name": memory.call_name_of(stored, names["name"] if names else None),
        "call_name_custom": stored is not None,
        "live_voice": bool(device["live_voice"]), "live_voice_test": config.LIVE_VOICE_TEST,
        # Reachy comes back 20 minutes after "not eaten yet" (quick fix 5; off by default).
        "meal_retry": bool(names and names["reachy_meal_retry"]),
        # The robot's microphone switch (quick fix 8; on by default) and the volume the robot last reported.
        "mic_muted": bool(names and names["reachy_mic_muted"]),
        "mic_volume": _mic_volume(device["status_detail"]),
        # The attention gate (on by default): answer only when called or looked at, little reactions to side talk.
        "attention": names is None or names.get("reachy_attention") is not False,
        # The wake call (on by default; the card shows it only with live_voice_test): wake 小慈 by name.
        "wake": names is None or names.get("reachy_wake") is not False,
        "robot_reachable": device["robot_reachable"],
        "landmark_fps": float(device["landmark_fps"]) if device["landmark_fps"] is not None else None,
        "camera": _camera(device["status_detail"]),
        # The check-in chat 小慈 holds now (RUNNING_CHAT_SQL), or None: the card's End conversation shows only then.
        "chat_id": str(chat) if chat is not None else None,
        "last_task": {"task_id": str(task["task_id"]), "status": task["status"],
                      "slot_time": _iso(task["slot_time"]), "finished_at": _iso(task["finished_at"])}
        if task else None,
    }


@router.post("/pairing")
async def pair(user: dict = Depends(get_consented_user)):
    """Create a device for this patient (replacing any active one); the token is shown once."""
    state = await consent_service.get_state(user["u_id"])
    if not consent_service.is_current(state, "robot_camera"):
        raise HTTPException(403, "robot_consent_required")
    device_id = str(uuid.uuid4())
    token = issue_token(device_id, user["u_id"])
    async with get_pool().acquire() as conn, conn.transaction():
        await conn.execute(
            "UPDATE reachy_device SET revoked_at = NOW() WHERE u_id = $1 AND revoked_at IS NULL", user["u_id"])
        await conn.execute(
            "INSERT INTO reachy_device (device_id, u_id, token_hash) VALUES ($1::uuid, $2, $3)",
            device_id, user["u_id"], hash_token(token))
    return {"device_id": device_id, "token": token}


@router.delete("/pairing")
async def unpair(user: dict = Depends(get_consented_user)):
    async with get_pool().acquire() as conn, conn.transaction():
        await reachy_tasks.revoke_devices(conn, user["u_id"], "unpaired")
    return {"paired": False}


@router.get("/status")
async def status(user: dict = Depends(get_consented_user)):
    async with get_pool().acquire() as conn:
        return await _status(conn, user["u_id"])


@router.patch("/settings")
async def settings(payload: SettingsPayload, user: dict = Depends(get_consented_user)):
    """A call name follows the rules of the patient's memory 'name' entry (422 invalid_call_name); an empty one goes
    back to the registered name (NULL). A changed name renders the opening ahead in the live voice (voice_lines).
    Switching meal_retry off cancels the meal retry still waiting, in the same transaction (quick fix 5). A mic_muted
    press is applied on the robot at once after the commit when it can be (quick fix 9, _apply_mic): the answer then
    has mic_applied."""
    call_name = None
    if payload.call_name is not None and payload.call_name.strip():
        call_name = memory.clean_call_name(payload.call_name)
        if call_name is None:
            raise HTTPException(422, "invalid_call_name")
    async with get_pool().acquire() as conn, conn.transaction():
        updated = await conn.fetchval(
            "UPDATE reachy_device SET auto_record = COALESCE($2, auto_record), live_voice = COALESCE($3, live_voice) "
            "WHERE u_id = $1 AND revoked_at IS NULL RETURNING device_id",
            user["u_id"], payload.auto_record, payload.live_voice)
        if updated is None:
            raise HTTPException(409, "robot_not_paired")
        if payload.call_name is not None:
            await conn.execute('UPDATE "user" SET reachy_call_name = $2 WHERE u_id = $1', user["u_id"], call_name)
        if payload.meal_retry is not None:
            await conn.execute('UPDATE "user" SET reachy_meal_retry = $2 WHERE u_id = $1', user["u_id"],
                               payload.meal_retry)
            if not payload.meal_retry:
                await reachy_tasks.cancel_meal_retries(conn, user["u_id"])
        if payload.mic_muted is not None:
            await conn.execute('UPDATE "user" SET reachy_mic_muted = $2 WHERE u_id = $1', user["u_id"],
                               payload.mic_muted)
        if payload.attention is not None:
            await conn.execute('UPDATE "user" SET reachy_attention = $2 WHERE u_id = $1', user["u_id"],
                               payload.attention)
        if payload.wake is not None:
            await conn.execute('UPDATE "user" SET reachy_wake = $2 WHERE u_id = $1', user["u_id"], payload.wake)
        status = await _status(conn, user["u_id"])
        if payload.mic_muted is not None:
            control, _ = robot_control.check(_detail(await conn.fetchval(CONTROL_SQL, updated)).get("control"))
    if payload.call_name is not None:   # after the commit: the render reads the new name on its own connection
        voice_lines.render_ahead_for_patient(user["u_id"])
    if payload.mic_muted is not None:   # after the commit: the heartbeat applies the saved switch whatever this does
        status["mic_applied"] = await _apply_mic(user["u_id"], updated, control, payload.mic_muted, status)
    return status


async def _apply_mic(u_id: int, device_id, control: dict | None, muted: bool, status: dict) -> bool:
    """Quick fix 9: the microphone button applies the switch on the robot at once (POST {url}/api/microphone with the
    robot app's key, robot_control.set_microphone), and keeps the volume the robot answered for the card, as a
    heartbeat keeps it. Only while the robot is online: an older address may belong to another machine now, and the
    key goes to the robot alone. True when the robot confirmed; false otherwise (no control address, offline, an
    error, a timeout, a 401), and the robot's next heartbeat applies the switch within about 10 s. One INFO line."""
    switched = "off" if muted else "on"
    if control is None:
        reason = "no control address"
    elif not status["online"]:
        reason = "robot offline"
    else:
        started = time.monotonic()
        volume, reason = await robot_control.set_microphone(control, muted)
        ms = round((time.monotonic() - started) * 1000)
    if reason is not None:
        log.info("microphone switched %s for patient %s: not applied directly (%s), the heartbeat will",
                 switched, u_id, reason)
        return False
    try:
        async with get_pool().acquire() as conn:
            await conn.execute(MIC_VOLUME_SQL, device_id, volume)
    except Exception:   # applied on the robot all the same; its next heartbeat reports the volume
        log.warning("microphone of patient %s: keeping the volume the robot answered failed", u_id, exc_info=True)
    status["mic_volume"] = volume
    log.info("microphone switched %s for patient %s: applied on the robot in %d ms", switched, u_id, ms)
    return True


@router.post("/checkin")
async def checkin_task(user: dict = Depends(get_consented_user)):
    """'Talk to Reachy now': a conversation-only task; the robot finds the patient, then chats."""
    u_id = user["u_id"]
    if not reachy_tasks.checkin_allowed(await consent_service.get_state(u_id)):
        raise HTTPException(403, "checkin_consent_required")
    now = datetime.now(timezone.utc)
    async with get_pool().acquire() as conn, conn.transaction():
        device = await conn.fetchval(
            "SELECT device_id FROM reachy_device WHERE u_id = $1 AND revoked_at IS NULL", u_id)
        if device is None:
            raise HTTPException(409, "robot_not_paired")
        task_id = await visits.send(conn, u_id, "talk_now", now=now)
        if task_id is None:
            raise HTTPException(403, "robot_consent_required")
    return {"task_id": task_id, "status": "queued", "slot_time": _iso(now)}


@router.post("/checkin/end")
async def end_checkin(payload: EndChatPayload, user: dict = Depends(get_consented_user)):
    """The Reachy card's 「結束對話」 / "End conversation" (16 Nov 2026), for when 小慈 missed the patient's goodbye:
    the running check-in chat ends as after a goodbye, with end reason live_session.WEB_END_REASON. It records, skips
    or aborts no dose and alerts nobody by itself; the post-chat work (summary, its risk backstop, memory) runs as after
    any ending.
    - The live chat (the patient's relay in api_device._live_chats): LiveRelay.end_on_web, at once; the robot says its
      usual closing and rests. 409 chat_ending when the relay already decided how the chat ends or falls back (its
      wrap-up still stores the last turns; a chat that falls back is then today's text chat, which a press a moment
      later ends), 409 medicine_in_progress while a medicine step or a reminder runs in it (LiveRelay.medicine_busy),
      409 patient_speaking while the patient may be in the middle of words the chat has not handled yet
      (LiveRelay.patient_speaking): an ending would drop them unscreened.
    - Today's text chat, or a live chat that fell back to it: the conversation ends here, as
      /api/device/conversations/{id}/end ends it. The robot learns it at its next turn: the patient's words are still
      screened, a risk gets the help line (api_device._turn_after_web_end), anything else 409, and the robot ends its
      chat as stopped, says its closing and rests. Until the patient speaks again (or its rest rule), it keeps
      listening: no server message reaches a text chat sooner. A turn still being answered is waited for by the
      post-chat work (after_chat.turn_running).
    409 no_chat_running when that conversation is not the patient's running chat (status chat_id): it ended meanwhile,
    or a newer one began. The answer: {ended: true, live: whether it was the live chat}."""
    u_id, conversation_id = user["u_id"], str(payload.conversation_id)
    relay = api_device._live_chats.get(u_id)
    if relay is not None and relay.conversation_id == conversation_id:
        if relay.outcome is not None:
            raise HTTPException(409, "chat_ending")
        if relay.medicine_busy():
            raise HTTPException(409, "medicine_in_progress")
        if relay.patient_speaking():
            raise HTTPException(409, "patient_speaking")
        relay.end_on_web()   # decides the ending: nothing was awaited since the outcome was read
        log.info("check-in chat %s of patient %s: ended on the web page (live chat)", conversation_id, u_id)
        return {"ended": True, "live": True}
    async with get_pool().acquire() as conn, conn.transaction():
        running = await conn.fetchval(RUNNING_CHAT_SQL, u_id)
        if running is None or str(running) != conversation_id:
            raise HTTPException(409, "no_chat_running")
        ended = await conn.fetchval(END_CHAT_SQL, conversation_id, live_session.WEB_END_REASON)
    if ended is not None:   # after the commit, as /end starts it
        _in_background(after_chat.process(conversation_id, u_id))
    log.info("check-in chat %s of patient %s: ended on the web page (text chat: the robot stops at its next turn)",
             conversation_id, u_id)
    return {"ended": True, "live": False}


@router.post("/tasks")
async def manual_task(payload: TaskPayload, user: dict = Depends(get_consented_user)):
    """'Use Reachy' (and the Reachy card's test alert): a manual task for that dose's 5-minute slot (its
    pending/missed doses that overdose protection lets start now). A dose it refuses gets 409 with the reason
    (dose_not_due_yet with its time, dose_too_soon, daily_max_reached, dose_expired) and the patient's sentence."""
    u_id = user["u_id"]
    async with get_pool().acquire() as conn, conn.transaction():
        dose = await conn.fetchrow(
            "SELECT intake_time_stamp FROM intake "
            "WHERE intk_id = $1 AND u_id = $2 AND intake_stats IN ('pending','missed')", payload.intk_id, u_id)
        if not dose:
            raise HTTPException(404, "dose_not_found")
        now = schedule.current_time()
        await dose_safety.check(conn, u_id, [payload.intk_id], at=now)
        device = await conn.fetchval(
            "SELECT device_id FROM reachy_device WHERE u_id = $1 AND revoked_at IS NULL", u_id)
        if device is None:
            raise HTTPException(409, "robot_not_paired")
        slot_time = _slot_key(dose["intake_time_stamp"])
        slot_end = slot_time + timedelta(minutes=schedule.SLOT_MINUTES)
        rows = await conn.fetch(
            "SELECT i.intk_id FROM intake i JOIN medication m ON m.med_id = i.med_id "
            "WHERE i.u_id = $1 AND i.intake_stats IN ('pending','missed') "
            "AND i.intake_time_stamp >= $2 AND i.intake_time_stamp < $3 "
            f"AND {dose_safety.startable_sql('i', '$4::timestamptz')} "
            "ORDER BY m.med_name, m.med_id, i.intk_id", u_id, slot_time, slot_end, now)
        # The slot's other doses come along only when nothing refuses them (a gap or a daily maximum of their own).
        allowed = set(await dose_safety.allowed(conn, u_id, [row["intk_id"] for row in rows], at=now))
        intk_ids = [row["intk_id"] for row in rows if row["intk_id"] in allowed or row["intk_id"] == payload.intk_id]
        intk_ids = intk_ids or [payload.intk_id]
        task_id = await visits.send(conn, u_id, "use_reachy", intk_ids, now=now, slot=slot_time)
        if task_id is None:
            raise HTTPException(403, "robot_consent_required")
        task = await conn.fetchrow(
            "SELECT task_id, status, slot_time, intk_ids FROM reachy_task WHERE task_id = $1::uuid", task_id)
        from app.services import demo_medicine
        await demo_medicine.begin(conn, task_id)
    return {"task_id": str(task["task_id"]), "status": task["status"], "slot_time": _iso(task["slot_time"]),
            "intk_ids": list(task["intk_ids"])}


async def _demo_medicine(conn, u_id: int) -> tuple[int | None, list[int]]:
    """The patient's demo medicine (None before the first press) and every dose of it, oldest first."""
    med_id = await conn.fetchval(
        "SELECT med_id FROM medication WHERE u_id = $1 AND prescription_meta->>'demo' = $2 "
        "ORDER BY med_id LIMIT 1", u_id, DEMO_MEDICINE)
    if med_id is None:
        return None, []
    return med_id, [row["intk_id"] for row in await conn.fetch(
        "SELECT intk_id FROM intake WHERE u_id = $1 AND med_id = $2 ORDER BY intk_id", u_id, med_id)]


async def _clear_demo_doses(conn, u_id: int, intk_ids: list[int]) -> bool:
    """The demo medicine's earlier doses go before a press makes a fresh one, so a press always works (a demo dose
    taken or waiting for family would refuse the next one as too soon under overdose protection): their open robot
    tasks holding demo doses alone are aborted (reason demo_reset), their open family requests expired as one expires
    on its own (another dose in such a request goes back to its previous status), then their rows are deleted, and
    their monitor_event and dose_emotion rows with them (ON DELETE CASCADE). A family button pressed later on such a
    request is answered that it has expired. An open task that also holds a real dose (the missed-dose job or 'Use
    Reachy' made it for a slot holding both) only loses the demo doses, in order: aborting it would cancel Reachy's
    visit for the real dose, mid-prompt when in progress (review of quick fix 6). The abort needs the overlap too, as
    an empty array is inside every array: a check-in task holds no dose and is never touched. True when a robot had
    leased one of the aborted tasks (it is in the middle of that visit)."""
    if not intk_ids:
        return False
    aborted = await conn.fetch(
        "UPDATE reachy_task SET status = 'aborted', finished_at = NOW(), lease_until = NULL, "
        "detail = COALESCE(detail, '{}'::jsonb) || jsonb_build_object('reason', 'demo_reset') "
        f"WHERE u_id = $1 AND status IN {reachy_tasks._OPEN_SQL} AND intk_ids && $2::int[] "
        "AND intk_ids <@ $2::int[] RETURNING lease_owner",
        u_id, intk_ids)
    await conn.execute(
        "UPDATE reachy_task SET intk_ids = ARRAY(SELECT intk_id "
        "FROM unnest(intk_ids) WITH ORDINALITY AS kept(intk_id, n) WHERE intk_id <> ALL($2::int[]) "
        f"ORDER BY n) WHERE u_id = $1 AND status IN {reachy_tasks._OPEN_SQL} "
        "AND intk_ids && $2::int[] AND NOT intk_ids <@ $2::int[]",
        u_id, intk_ids)
    now = datetime.now(timezone.utc)
    for row in await conn.fetch(
            "SELECT confirmation_id FROM dose_confirmation WHERE u_id = $1 AND resolution IS NULL "
            "AND intk_ids && $2::int[] ORDER BY created_at", u_id, intk_ids):
        await dose_confirmation._expire(conn, str(row["confirmation_id"]), now)
    await conn.execute("DELETE FROM intake WHERE u_id = $1 AND intk_id = ANY($2::int[])", u_id, intk_ids)
    return any(row["lease_owner"] is not None for row in aborted)


@router.post("/demo/reset-today")
async def reset_today_doses(user: dict = Depends(get_consented_user)):
    from app.services import dose_reset
    return await dose_reset.reset_today(user["u_id"])


@router.post("/demo-dose")
async def demo_dose(user: dict = Depends(get_consented_user)):
    """Quick fix 6, 'Demo dose: Acetal 500mg': one press, and Reachy comes at once for a dose of the demo medicine.

    One transaction, all or nothing. The robot must be paired (409 robot_not_paired). The demo medicine is made, or
    made active again, topped up to DEMO_STOCK when below DEMO_STOCK_LOW, and given back what makes it the demo (its
    name, no dose time, after meals, one tablet, the default limits: the Medications edit form keeps the demo flag
    through any edit); a medicine of the same name without the demo flag is never touched. Its earlier doses are
    cleared (_clear_demo_doses). A fresh dose is made as Take Now makes an ad-hoc one (never on a whole minute, so it
    never expires: dose_safety.is_ad_hoc), with reminder_sent set (Reachy is sent now; no "upcoming" reminder), and
    overdose protection judges it as for 'Use Reachy'. Reachy is sent as POST /api/reachy/tasks sends it: a manual task
    holding only that dose, for its 5-minute slot (403 robot_consent_required without the robot's consent). 409
    slot_busy when that slot is not the demo's to take: another task already holds it, which would not bring Reachy
    for this dose; or another dose of the patient's in it is still open (pending, missed, or waiting for family, which
    'not taken' makes pending again), whose next visit, 'Use Reachy' or the missed-dose job's retry, would get the
    demo task instead (one open task per slot; review of quick fix 6). From there on it is the normal flow of a dose.

    A press that PostgreSQL ends to break a deadlock (with the robot's confirmation for the earlier demo dose, which
    locks that dose and then its task, the other way round) starts once more; a second one is an error."""
    try:
        return await _demo_dose(user["u_id"])
    except Exception as error:
        if getattr(error, "sqlstate", None) != DEADLOCK:
            raise
        log.info("demo dose press of patient %s ended by a deadlock: trying once more", user["u_id"])
    return await _demo_dose(user["u_id"])


@router.post("/demo-dose/end")
async def end_demo_dose(user: dict = Depends(get_consented_user)):
    """The demo booth's 「結束示範吃藥」 (8 Dec 2026): the demo medicine's visit ends now. Its doses, their tasks and
    their open family requests are cleared as the next press clears them (_clear_demo_doses), in one transaction under
    the press's lock; real doses and check-in tasks are never touched. When the robot had leased one of those tasks,
    the patient's robot camera sessions end after the commit (MonitorRegistry.end_robot): 小慈's next frame gets 409,
    she reads her task again, finds it gone and rests (robot app: SessionLost, _recover, TaskGone). A visit waiting for
    family's answer sends no frames and notices when that wait ends. The answer: {cleared: the demo doses removed,
    robot_stopped: whether 小慈 was in that visit}."""
    u_id = user["u_id"]
    async with get_pool().acquire() as conn, conn.transaction():
        await conn.execute(DEMO_LOCK_SQL, u_id)
        _, doses = await _demo_medicine(conn, u_id)
        held = await _clear_demo_doses(conn, u_id, doses)
    if held:   # after the commit: her re-read must find the task gone
        await registry.end_robot(u_id)
    log.info("demo dose of patient %s ended on the booth: %d doses cleared, robot %s", u_id, len(doses),
             "stopped" if held else "not in that visit")
    return {"cleared": len(doses), "robot_stopped": held}


async def _demo_dose(u_id: int) -> dict:
    """One attempt of demo_dose, in one transaction."""
    async with get_pool().acquire() as conn, conn.transaction():
        device = await conn.fetchval(
            "SELECT device_id FROM reachy_device WHERE u_id = $1 AND revoked_at IS NULL", u_id)
        if device is None:
            raise HTTPException(409, "robot_not_paired")
        # Two presses at once (two tabs) wait for each other, so they never make two demo medicines.
        await conn.execute(DEMO_LOCK_SQL, u_id)
        med_id, doses = await _demo_medicine(conn, u_id)
        if med_id is None:
            med_id = await conn.fetchval(
                "INSERT INTO medication (u_id, med_name, schedule_time, instructions, pills_remaining, is_active, "
                "prescription_meta, dose_form, units_per_dose) "
                "VALUES ($1, $2, $3::jsonb, $4, $5, TRUE, $6::jsonb, 'solid_oral', 1) RETURNING med_id",
                u_id, DEMO_NAME, json.dumps(DEMO_SCHEDULE), DEMO_INSTRUCTIONS, DEMO_STOCK,
                json.dumps({"demo": DEMO_MEDICINE}))
        else:
            await _clear_demo_doses(conn, u_id, doses)
            await conn.execute(
                "UPDATE medication SET med_name = $2, schedule_time = $3::jsonb, instructions = $4, "
                "dose_form = 'solid_oral', units_per_dose = 1, min_interval_minutes = NULL, max_daily_doses = NULL, "
                "is_active = TRUE, archived_at = NULL, "
                "pills_remaining = CASE WHEN pills_remaining < $5 THEN $6 ELSE pills_remaining END WHERE med_id = $1",
                med_id, DEMO_NAME, json.dumps(DEMO_SCHEDULE), DEMO_INSTRUCTIONS, DEMO_STOCK_LOW, DEMO_STOCK)
        now = schedule.current_time()
        if (now.second, now.microsecond) == (0, 0):
            now += timedelta(microseconds=1)
        slot_time = _slot_key(now)
        slot_end = slot_time + timedelta(minutes=schedule.SLOT_MINUTES)
        open_dose = await conn.fetchval(
            "SELECT intk_id FROM intake WHERE u_id = $1 "
            "AND intake_stats IN ('pending','missed','pending_confirmation') "
            "AND intake_time_stamp >= $2 AND intake_time_stamp < $3 ORDER BY intk_id LIMIT 1",
            u_id, slot_time, slot_end)
        if open_dose is not None:
            raise HTTPException(409, "slot_busy")   # another dose of this slot is still open (see the docstring)
        intk_id = await conn.fetchval(
            "INSERT INTO intake (u_id, med_id, intake_time_stamp, intake_stats, notify_stats, reminder_sent) "
            "VALUES ($1, $2, $3, 'pending', 'pending', TRUE) RETURNING intk_id", u_id, med_id, now)
        await dose_safety.check(conn, u_id, [intk_id], at=now)
        task_id = await visits.send(conn, u_id, "demo_dose", [intk_id], now=now, slot=slot_time)
        if task_id is None:
            raise HTTPException(403, "robot_consent_required")
        task = await conn.fetchrow(
            "SELECT task_id, status, slot_time, intk_ids FROM reachy_task WHERE task_id = $1::uuid", task_id)
        if intk_id not in list(task["intk_ids"]):
            raise HTTPException(409, "slot_busy")
        from app.services import demo_medicine
        await demo_medicine.begin(conn, task_id)
    return {"task_id": str(task["task_id"]), "status": task["status"], "intk_id": intk_id, "med_id": med_id,
            "med_name": DEMO_NAME}
