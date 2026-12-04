"""Patient-timed medicine search, with patient and family escalation before the cutoff.

The search clock starts when the robot reports searching, never while a visit waits
in the queue. Deadlines and progress live on reachy_task for restart recovery.
"""

import asyncio
import json
import logging
from datetime import datetime, timedelta, timezone

from app import config
from app.database import get_pool
from app.services import consent_service, line_pause, outbox, robot_timings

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


async def _notice(conn, task, stage, *, skipped_ids=None):
    state = await consent_service.fetch_state(conn, task["u_id"])
    if not consent_service.is_current(state, "core"):
        return
    head = await conn.fetchrow('SELECT name, line_id FROM "user" WHERE u_id = $1', task["u_id"])
    meds = await conn.fetch(
        "SELECT m.med_name FROM intake i JOIN medication m ON m.med_id = i.med_id "
        "WHERE i.u_id = $1 AND i.intk_id = ANY($2::int[]) ORDER BY i.intk_id",
        task["u_id"], list(skipped_ids if skipped_ids is not None else task["intk_ids"]))
    name = (head["name"] if head else None) or "您"
    names = "、".join(row["med_name"] for row in meds)
    if stage == SEARCH_SECONDS:
        text = (f"用藥提醒：{name}未在鏡頭前就座，這次用藥已記為跳過（尚未確認服用）。\n"
                f"藥物：{names}\n請關心確認狀況；回來後可呼叫「小慈」繼續這次服藥。")
    elif stage == FAMILY_HELP_SECONDS:
        text = (f"用藥協助：小慈還在等候{name}到鏡頭前服藥，請家人協助提醒或陪同就座。\n"
                f"藥物：{names}\n目前尚未確認服用，這次服藥流程仍在等候中。")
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
    if stage in (FAMILY_HELP_SECONDS, SEARCH_SECONDS):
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
                "SELECT COALESCE(remind_after_retries, 3) FROM notification_settings WHERE u_id = $1", task["u_id"])
            fields["demo_search"]["demo_rounds"] = 1 + (retries if retries is not None else 3)
    await _put(conn, task["task_id"], fields)
    await _notice(conn, task, 0)
    return {**dict(task), "detail": {**meta, **fields}}


async def patient_found(conn, task):
    """Finding the patient ends this search and its clock: a later search of the same visit (family said "not taken",
    4 Dec 2026) starts a fresh one. In the demo it also ends absence retries, even if the robot later reports them
    absent again."""
    search = detail(task).get("demo_search")
    if not search:
        return task
    fields = {"demo_search": {**search, "active": False}}
    if config.REACHY_DEMO_MODE:
        fields["demo_search"]["retry_stopped"] = True
    await _put(conn, task["task_id"], fields)
    return {**dict(task), "detail": {**detail(task), **fields}}


async def _retry(conn, task, search, now):
    # 30 Nov 2026, task 3590246c: the first absent search skipped doses 1434/1550,
    # so the minute job could never retry them. Keep them open until the last round.
    # Nest the counter in demo_search: device status already preserves this server
    # field, including on the deployed server without the separate chat-handoff change.
    from app.services import dose_safety, reachy_tasks, schedule
    if search.get("retry_stopped"):
        return False
    round_no = search.get("demo_round", 1)
    rounds = search.get("demo_rounds")
    if rounds is None:
        retries = await conn.fetchval(
            "SELECT COALESCE(remind_after_retries, 3) FROM notification_settings WHERE u_id = $1", task["u_id"])
        rounds = 1 + (retries if retries is not None else 3)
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
    not_before = now + timedelta(seconds=retry_seconds)
    ids = await dose_safety.allowed(conn, task["u_id"], ids, at=not_before)
    if not ids:
        return False
    expires_at = max(task.get("expires_at") or not_before,
                     not_before + timedelta(minutes=reachy_tasks.MANUAL_TASK_MIN_MINUTES))
    try:
        async with conn.transaction():
            # Free the same slot inside this transaction; its unique open-slot index
            # also stops a simultaneous minute-job enqueue creating a second visit.
            await conn.execute(
                "UPDATE reachy_task SET status = 'not_found', finished_at = $2, lease_until = NULL "
                "WHERE task_id = $1::uuid", str(task["task_id"]), now)
            successor = await reachy_tasks.enqueue_reachy_task(
                conn, task["u_id"], task["slot_time"], ids, "upcoming", expires_at,
                at=not_before, not_before=not_before,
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
    # under the same lock so it cannot skip doses or queue a second successor.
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
        "UPDATE intake SET intake_stats = 'skipped', taken_notified = FALSE "
        "WHERE u_id = $1 AND intk_id = ANY($2::int[]) AND intake_stats IN ('pending','missed') "
        "RETURNING intk_id", task["u_id"], list(task["intk_ids"]))
    ids = [row["intk_id"] for row in rows]
    await conn.execute(
        "UPDATE reachy_task SET status = 'not_found', finished_at = NOW(), lease_until = NULL "
        "WHERE task_id = $1::uuid", str(task["task_id"]))
    await _put(conn, task["task_id"], {"demo_waiting": bool(ids), "demo_skipped_ids": ids,
                                      "reason": "demo_patient_absent"})
    if ids and not (search or {}).get("family_alerted"):
        await _notice(conn, task, SEARCH_SECONDS, skipped_ids=ids)
    log.info("demo medicine %s: patient absent, %d doses skipped; waiting for name call", task["task_id"], len(ids))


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
            elif elapsed >= family_at and not search.get("family_alerted"):
                ids = await _pending_ids(conn, task)
                if ids:
                    await _notice(conn, task, FAMILY_HELP_SECONDS, skipped_ids=ids)
                await _put(conn, task["task_id"], {"demo_search": {**search, "family_alerted": True}})
            elif patient_at <= elapsed < family_at and not search.get("reminded"):
                ids = await _pending_ids(conn, task)
                if ids:
                    await _notice(conn, task, PATIENT_REMINDER_SECONDS, skipped_ids=ids)
                await _put(conn, task["task_id"], {"demo_search": {**search, "reminded": True}})


async def _pending_ids(conn, task):
    rows = await conn.fetch(
        "SELECT intk_id FROM intake WHERE u_id = $1 AND intk_id = ANY($2::int[]) "
        "AND intake_stats IN ('pending','missed') ORDER BY intk_id", task["u_id"], list(task["intk_ids"]))
    return [row["intk_id"] for row in rows]


async def resume(conn, u_id, request_id, now=None):
    """Wake confirmation already passed. Resume only this demo's automatically skipped doses.

    Restoring pending and the native safety checks share the wake transaction: a refusal
    rolls everything back. No face verification is waived by a medicine wake.
    """
    from app.services import dose_safety, reachy_tasks
    task = await conn.fetchrow(
        "SELECT * FROM reachy_task WHERE u_id = $1 AND status = 'not_found' "
        "AND detail->>'demo_waiting' = 'true' ORDER BY finished_at DESC LIMIT 1 FOR UPDATE", u_id)
    if not task:
        return None
    ids = detail(task).get("demo_skipped_ids", [])
    rows = await conn.fetch(
        "UPDATE intake i SET intake_stats = 'pending' FROM medication m "
        "WHERE i.med_id = m.med_id AND i.u_id = $1 AND i.intk_id = ANY($2::int[]) "
        "AND i.intake_stats = 'skipped' AND m.is_active = TRUE RETURNING i.intk_id", u_id, ids)
    ids = [row["intk_id"] for row in rows]
    if not ids:
        await _put(conn, task["task_id"], {"demo_waiting": False})
        return None
    now = now or datetime.now(timezone.utc)
    await dose_safety.check(conn, u_id, ids, at=now)
    task_id = await reachy_tasks.enqueue_reachy_task(
        conn, u_id, now, ids, "manual", now + timedelta(minutes=15), at=now,
        detail={"demo_resume": True, "demo_wake_request_id": request_id})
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
