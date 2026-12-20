"""Patient-timed medicine search, with one family notice after the last absent call.

The search clock starts when the robot reports searching, never while a visit waits
in the queue. Deadlines and progress live on reachy_task for restart recovery.
"""

import asyncio
import json
import logging
from datetime import datetime, timezone

from app import config
from app.database import get_pool
from app.services.dose_medicine import dose_medicine_names
from app.services.face_recognition_service import FaceRecognitionService
from app.services.reminder_settings import REMINDER_DEFAULTS, reminder_sql
from app.services import consent_service, dose_state, line_pause, outbox, robot_timings, visits

log = logging.getLogger(__name__)
_worker = None
PATIENT_REMINDER_SECONDS = 16
FAMILY_HELP_SECONDS = 25
SEARCH_SECONDS = 30
DEMO_RETRY_SECONDS = 10


def search_stages(seconds):
    patient = max(1, min(seconds - 2, round(seconds * PATIENT_REMINDER_SECONDS / SEARCH_SECONDS)))
    family = max(patient + 1, min(seconds - 1, round(seconds * FAMILY_HELP_SECONDS / SEARCH_SECONDS)))
    return patient, family


def detail(task):
    value = task.get("detail") or {}
    return json.loads(value) if isinstance(value, str) else dict(value)


async def _put(conn, task_id, fields):
    await conn.execute(
        "UPDATE reachy_task SET detail = COALESCE(detail, '{}'::jsonb) || $2::jsonb "
        "WHERE task_id = $1::uuid", str(task_id), json.dumps(fields))


async def _notice(conn, task, stage, *, dose_ids=None):
    state = await consent_service.fetch_state(conn, task["u_id"])
    if not consent_service.is_current(state, "core"):
        return
    head = await conn.fetchrow('SELECT name, line_id, face_label FROM "user" WHERE u_id = $1', task["u_id"])
    names = await dose_medicine_names(
        conn, task["u_id"], dose_ids if dose_ids is not None else task["intk_ids"])
    name = (head["name"] if head else None) or "您"
    if stage == SEARCH_SECONDS and head and not FaceRecognitionService.knows(head["face_label"] or ""):
        # Nobody can be recognised as this patient, also not when they stand there: "not found" would be a false alarm
        text = (f"用藥提醒：小慈沒有記錄到{name}吃藥。小慈還不認得{name}的臉，人在面前也認不出來，請您聯絡關心一下。\n"
                f"藥物：{names}\n請{name}登入 App 重新拍臉部照片；這次吃了藥，請在 App 的「今天的藥」記錄。")
    elif stage == SEARCH_SECONDS:
        search = detail(task).get("demo_search") or {}
        # Found and then lost from view is not "not found" (retry_stopped, patient_found).
        absent = "" if search.get("retry_stopped") else f"小慈找了{search.get('demo_round', 1)}次都沒有找到人，"
        text = (f"用藥提醒：{name}還沒有吃藥。{absent}請您聯絡關心一下。\n"
                f"藥物：{names}\n{name}回來後說「小慈」，就可以繼續這次服藥。")
    else:
        text = (f"{name}，吃藥的時間到了，請來坐在我面前吃藥。" if stage == 0 else
                f"{name}，提醒您，請來坐在我面前，讓鏡頭看見您，我陪您吃藥。")
        text += f"\n藥物：{names}"
    messages = [{"type": "text", "text": text}]
    prefix = f"demo_medicine:{task['task_id']}:{stage}"
    if stage in (0, PATIENT_REMINDER_SECONDS) and head and head["line_id"]:
        await outbox.enqueue(conn, u_id=task["u_id"], recipient_line_id=head["line_id"],
                             kind=line_pause.MED_REMINDER, priority=0, messages=messages,
                             dedupe_key=f"{prefix}:patient")
    if stage == SEARCH_SECONDS:
        await outbox.enqueue_to_contacts(conn, task["u_id"], kind=line_pause.MED_REMINDER,
                                        priority=0, messages=messages, dedupe_prefix=prefix,
                                        contact_flag="notify_skipped")


async def begin(conn, task_id, now=None):
    if not config.REACHY_DEMO_MODE:
        return
    task = await conn.fetchrow("SELECT * FROM reachy_task WHERE task_id = $1::uuid FOR UPDATE", str(task_id))
    if not task or not task["intk_ids"] or task["status"] not in ("queued", "leased", "searching"):
        return
    search = detail(task).get("demo_search") or {}
    if search and search.get("demo_round", 1) == 1:
        return  # repeated button/API response: do not reset the clock or duplicate LINE
    now = now or datetime.now(timezone.utc)
    # 30 Nov 2026: a new medicine press replaces the absent-patient retry chain,
    # including a queued successor that enqueue_reachy_task returned for this slot.
    await conn.execute(
        "UPDATE reachy_task SET status = 'aborted', finished_at = $3, lease_until = NULL, "
        "detail = detail || jsonb_build_object('reason', 'demo_superseded') "
        "WHERE u_id = $1 AND task_id <> $2::uuid AND status IN ('queued','leased','searching') "
        "AND detail->'demo_search' ? 'demo_round'", task["u_id"], str(task_id), now)
    if search.get("demo_round", 1) > 1:
        await conn.execute("UPDATE reachy_task SET not_before = NULL WHERE task_id = $1::uuid", str(task_id))
    # An explicit new medicine press supersedes an earlier invitation to return.
    await conn.execute(
        "UPDATE reachy_task SET detail = detail || '{\"demo_waiting\": false}'::jsonb "
        "WHERE u_id = $1 AND detail->>'demo_waiting' = 'true'", task["u_id"])
    await _put(conn, task_id, {"demo_search": {"started_at": now.isoformat(),
                                              "active": False, "reminded": False,
                                              "demo_round": 1}})
    if task["status"] == "searching":
        task = {**dict(task), "detail": {**detail(task), "demo_search": {"demo_round": 1}}}
        await begin_search(conn, task, now)
    log.info("demo medicine %s: prepared; invitation and clock start with robot search", task_id)


async def begin_search(conn, task, now=None):
    """Arm every medicine search, regardless of source or the legacy demo switch."""
    if task["status"] != "searching" or not task["intk_ids"] or task["reason"] in ("checkin", "family_call"):
        return task
    meta = detail(task)
    search = meta.get("demo_search") or {}
    if search.get("active"):
        return task
    now = now or datetime.now(timezone.utc)
    # 30 Nov 2026: capture when searching starts, not when queued; a dashboard save cannot move this deadline.
    timings = await robot_timings.read(conn, task["u_id"])
    fields = {"demo_search": {**search, "started_at": now.isoformat(), "active": True, "reminded": False,
                              "search_seconds": timings["medicine_search_seconds"]}}
    if config.REACHY_DEMO_MODE:
        fields["demo_search"].setdefault("demo_round", 1)
        fields["demo_search"].setdefault("retry_seconds", timings["medicine_retry_seconds"])
        if "demo_rounds" not in fields["demo_search"]:
            retries = await conn.fetchval(
                f"SELECT {reminder_sql('remind_after_retries')} FROM notification_settings WHERE u_id = $1", task["u_id"])
            fields["demo_search"]["demo_rounds"] = max(
                1, retries if retries is not None else REMINDER_DEFAULTS["remind_after_retries"])
    await _put(conn, task["task_id"], fields)
    await _notice(conn, task, 0)
    return {**dict(task), "detail": {**meta, **fields}}


async def patient_found(conn, task):
    """Finding the patient ends absence retries even if the robot later reports them absent again."""
    search = detail(task).get("demo_search")
    if not config.REACHY_DEMO_MODE or not search:
        return task
    fields = {"demo_search": {**search, "retry_stopped": True}}
    await _put(conn, task["task_id"], fields)
    return {**dict(task), "detail": {**detail(task), **fields}}


async def _retry(conn, task, search, now):
    # 30 Nov 2026, task 3590246c: the first absent search skipped doses 1434/1550,
    # so the minute job could never retry them. Keep them open for the name call.
    # Nest the counter in demo_search: device status already preserves this server
    # field, including on the deployed server without the separate chat-handoff change.
    from app.services import dose_safety, schedule
    if search.get("retry_stopped"):
        return False
    round_no = search.get("demo_round", 1)
    rounds = search.get("demo_rounds")
    if rounds is None:
        retries = await conn.fetchval(
            f"SELECT {reminder_sql('remind_after_retries')} FROM notification_settings WHERE u_id = $1", task["u_id"])
        rounds = max(1, retries if retries is not None else REMINDER_DEFAULTS["remind_after_retries"])
    retry_seconds = search.get("retry_seconds")
    if retry_seconds is None:
        retry_seconds = (await robot_timings.read(conn, task["u_id"]))["medicine_retry_seconds"]
    search.update(demo_round=round_no, demo_rounds=rounds, retry_seconds=retry_seconds)
    await _put(conn, task["task_id"], {"demo_search": search})
    if round_no >= rounds:
        return False
    rows = await conn.fetch(
        "SELECT intk_id FROM intake WHERE u_id = $1 AND intk_id = ANY($2::int[]) "
        "AND intake_stats IN ('pending','missed') ORDER BY intk_id FOR UPDATE",
        task["u_id"], list(task["intk_ids"]))
    ids = [row["intk_id"] for row in rows]
    if not ids:
        return False
    not_before = visits.goes_at("nobody_found", now, retry_seconds)
    ids = await dose_safety.allowed(conn, task["u_id"], ids, at=not_before)
    if not ids:
        return False
    try:
        async with conn.transaction():
            # Free the same slot inside this transaction; its unique open-slot index
            # also stops a simultaneous minute-job enqueue creating a second visit.
            await conn.execute(
                "UPDATE reachy_task SET status = 'not_found', finished_at = $2, lease_until = NULL "
                "WHERE task_id = $1::uuid", str(task["task_id"]), now)
            successor = await visits.send(
                conn, task["u_id"], "nobody_found", ids, now=now, slot=task["slot_time"], seconds=retry_seconds,
                until=task.get("expires_at"),
                detail={"demo_search": {"started_at": not_before.isoformat(), "active": False,
                                        "reminded": False, "demo_retry": True,
                                        "demo_round": round_no + 1, "demo_rounds": rounds,
                                        "retry_seconds": retry_seconds}})
    except schedule.DoseRefused:
        return False
    if successor is None:
        return False
    await _put(conn, task["task_id"], {"demo_waiting": False, "reason": "demo_patient_absent",
                                      "demo_search": {**search, "retry_task": successor}})
    log.info("demo medicine %s: patient absent (round %d of %d); 小慈 tries again in %d s as %s",
             task["task_id"], round_no, rounds, retry_seconds, successor)
    return True


async def expire(conn, task, now=None):
    """Caller holds the task lock; touch only doses still pending/missed, never a taken dose."""
    # A repeated caller may still hold the pre-expiry row; read the persisted link
    # under the same lock so it cannot repeat the notice or queue a second successor.
    task = await conn.fetchrow("SELECT * FROM reachy_task WHERE task_id = $1::uuid FOR UPDATE", str(task["task_id"]))
    if not task or task["reason"] in ("checkin", "family_call"):
        return
    meta = detail(task)
    search = meta.get("demo_search")
    if ((not search and meta.get("reason") != "medicine_patient_absent") or meta.get("demo_waiting")
            or (search or {}).get("retry_task")
            or task["status"] not in ("queued", "leased", "searching", "not_found")):
        return
    if config.REACHY_DEMO_MODE and await _retry(conn, task, search or {}, now or datetime.now(timezone.utc)):
        return
    rows = await conn.fetch(
        "SELECT intk_id FROM intake "
        "WHERE u_id = $1 AND intk_id = ANY($2::int[]) AND intake_stats IN ('pending','missed') "
        "ORDER BY intk_id FOR UPDATE", task["u_id"], list(task["intk_ids"]))
    ids = [row["intk_id"] for row in rows]
    await conn.execute(
        "UPDATE reachy_task SET status = 'not_found', finished_at = NOW(), lease_until = NULL "
        "WHERE task_id = $1::uuid", str(task["task_id"]))
    await _put(conn, task["task_id"], {"demo_waiting": bool(ids), "demo_waiting_ids": ids,
                                      "reason": "demo_patient_absent"})
    if ids:
        await _notice(conn, task, SEARCH_SECONDS, dose_ids=ids)
    log.info("demo medicine %s: patient absent, %d doses open; waiting for name call", task["task_id"], len(ids))


async def sweep(now=None):
    now = now or datetime.now(timezone.utc)
    async with get_pool().acquire() as conn, conn.transaction():
        tasks = await conn.fetch(
            "SELECT * FROM reachy_task WHERE status = 'searching' "
            "AND detail ? 'demo_search' ORDER BY slot_time FOR UPDATE SKIP LOCKED")
        for task in tasks:
            meta = detail(task)
            search = meta["demo_search"]
            if search.get("active") is False:
                continue
            elapsed = (now - datetime.fromisoformat(search["started_at"])).total_seconds()
            seconds = search.get("search_seconds", SEARCH_SECONDS)
            patient_at, family_at = search_stages(seconds)
            if elapsed >= seconds:
                await expire(conn, task, now)
            elif patient_at <= elapsed < family_at and not search.get("reminded"):
                ids = await _pending_ids(conn, task)
                if ids:
                    await _notice(conn, task, PATIENT_REMINDER_SECONDS, dose_ids=ids)
                await _put(conn, task["task_id"], {"demo_search": {**search, "reminded": True}})


async def _pending_ids(conn, task):
    rows = await conn.fetch(
        "SELECT intk_id FROM intake WHERE u_id = $1 AND intk_id = ANY($2::int[]) "
        "AND intake_stats IN ('pending','missed') ORDER BY intk_id", task["u_id"], list(task["intk_ids"]))
    return [row["intk_id"] for row in rows]


async def resume(conn, u_id, request_id, now=None):
    """Wake confirmation already passed. Resume this visit's open or legacy skipped doses.

    Restoring pending and the native safety checks share the wake transaction: a refusal
    rolls everything back. No face verification is waived by a medicine wake.
    """
    from app.services import dose_safety
    task = await conn.fetchrow(
        "SELECT * FROM reachy_task WHERE u_id = $1 AND status = 'not_found' "
        "AND detail->>'demo_waiting' = 'true' ORDER BY finished_at DESC LIMIT 1 FOR UPDATE", u_id)
    if not task:
        return None
    meta = detail(task)
    ids = meta.get("demo_waiting_ids", meta.get("demo_skipped_ids", []))
    ids = await dose_state.move(conn, u_id, ids, "name_call", only_if=(
        "EXISTS (SELECT 1 FROM medication m WHERE m.med_id = intake.med_id AND m.is_active = TRUE)"))
    if not ids:
        await _put(conn, task["task_id"], {"demo_waiting": False})
        return None
    now = now or datetime.now(timezone.utc)
    await dose_safety.check(conn, u_id, ids, at=now)
    said_no = "family_denied" in (meta.get("outcomes") or {}).values()
    task_id = await visits.send(conn, u_id, "name_call", ids, now=now,
                                detail={"demo_resume": True, "demo_wake_request_id": request_id,
                                        **({"family_said_no": True} if said_no else {})})
    if task_id is None:
        raise ValueError("robot_consent_required")
    await _put(conn, task["task_id"], {"demo_waiting": False, "demo_resumed_task": task_id})
    # The returning patient gets a fresh thirty-second window when the robot starts searching.
    log.info("demo medicine %s: name call resumes pill mode as %s", task["task_id"], task_id)
    return task_id


async def _run():
    while True:
        try:
            await sweep()
            # Wake after the deadline transaction committed (enqueue wakes while
            # inside it); the dispatcher should not sleep five seconds past a stage.
            outbox.wake()
        except Exception:
            log.exception("demo medicine deadline sweep failed")
        await asyncio.sleep(0.25)


def start():
    global _worker
    if _worker is None or _worker.done():
        _worker = asyncio.create_task(_run(), name="demo-medicine-deadlines")


async def stop():
    global _worker
    if _worker is not None:
        _worker.cancel()
        try:
            await _worker
        except asyncio.CancelledError:
            pass
        _worker = None
