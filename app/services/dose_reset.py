"""Demo-only reset. No notification producers or normal confirmation resolvers run here.

The SPA/monitor/caregiver paths debit only medication.pills_remaining; units_taken
is their receipt (NULL on old rows means one, zero means no stock was removed).
medication_supply records deliveries, not doses. Legacy total_intake/medication's
actual_intake_time have no per-dose provenance and are not used by dose safety;
leave those legacy display counters rather than guess which route wrote them.
Emotion, dose_emotion, videos and delivered notifications remain historical evidence.
"""

import logging
from collections import Counter
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from fastapi import HTTPException

from app import config
from app.database import get_pool
from app.jobs.missed_dose_job import _slot_key
from app.services import schedule
from app.services.reachy_tasks import meal_retry_waiting_sql

log = logging.getLogger(__name__)
STATUSES = ("taken", "pending_confirmation", "skipped", "missed")
SCOPE_SQL = (
    "i.u_id = $1 AND m.u_id = $1 AND m.is_active = TRUE "
    "AND i.intake_time_stamp >= $2 AND i.intake_time_stamp < $3 "
    "AND i.intake_stats IN ('taken','pending_confirmation','skipped','missed')"
)
DOSES_SQL = (
    "SELECT i.intk_id, i.med_id, i.intake_stats, i.units_taken, i.intake_time_stamp, "
    "COALESCE(ns.remind_after_minutes, 10) AS remind_after_minutes, "
    "COALESCE(ns.remind_after_retries, 3) AS remind_after_retries, "
    f"{meal_retry_waiting_sql('i')} AS meal_retry_waiting "
    "FROM intake i JOIN medication m ON m.med_id = i.med_id "
    "LEFT JOIN notification_settings ns ON ns.u_id = i.u_id WHERE " + SCOPE_SQL
    + " ORDER BY i.intk_id FOR UPDATE OF i, m NOWAIT"
)
CONFIRMATIONS_SQL = (
    "SELECT c.confirmation_id, c.intk_ids FROM dose_confirmation c "
    "WHERE c.u_id = $1 AND c.resolution IS NULL AND EXISTS ("
    "SELECT 1 FROM intake i JOIN medication m ON m.med_id = i.med_id WHERE " + SCOPE_SQL
    + " AND i.intk_id = ANY(c.intk_ids)) ORDER BY c.confirmation_id FOR UPDATE OF c NOWAIT"
)
TASKS_SQL = (
    "SELECT task_id FROM reachy_task WHERE u_id = $1 "
    "AND status IN ('queued','leased','searching','in_progress') "
    "AND cardinality(intk_ids) > 0 FOR UPDATE NOWAIT"
)


def _past_window(row, now: datetime) -> bool:
    """Match the missed job's final-alert branch, including its meal hold.

    Both scheduled and ad-hoc doses use the five-minute bucket. The robot task's
    expiry (retries + 1) is later than the final alert and is not this deadline.
    With zero retries the job still requires time_since_slot > 0.
    """
    slot = _slot_key(row["intake_time_stamp"])
    deadline = slot + timedelta(minutes=row["remind_after_minutes"] * row["remind_after_retries"])
    return (not row["meal_retry_waiting"] and row["intake_time_stamp"] <= now
            and now > slot and now >= deadline)


def require_idle(u_id: int) -> None:
    """Use the existing process registries; a conversation-only camera is allowed."""
    from app.routers import api_device
    from app.services.intake_detection import IntakeDetectionService, SESSION_ACTIVE_TTL_SECONDS
    from app.services.monitor_service import registry

    relay = api_device._live_chats.get(u_id)
    if relay is not None and relay.medicine_busy():
        raise HTTPException(409, "medicine_in_progress")
    observe_detectors = set()
    for state in tuple(registry.sessions.values()):
        if state.u_id != u_id or state.ended:
            continue
        if state.intk_id is not None or state.started_mode == "dose":
            raise HTTPException(409, "monitor_in_progress")
        observe_detectors.add(state.detector_session_id)
    detector = IntakeDetectionService._instance
    if detector is not None:
        now = detector._clock()
        for state in tuple(detector._sessions.values()):
            if (state.user_id == u_id and not state.ended
                    and state.session_id not in observe_detectors
                    and (state.borrowers or now - state.last_active < SESSION_ACTIVE_TTL_SECONDS)):
                raise HTTPException(409, "monitor_in_progress")


async def reset_today(u_id: int) -> dict:
    if not config.REACHY_DEMO_MODE:
        raise HTTPException(404, "demo_mode_disabled")
    require_idle(u_id)
    now = schedule.current_time()
    start = datetime.combine(now.astimezone(ZoneInfo(config.MEDCARE_TIMEZONE)).date(), time.min,
                             tzinfo=ZoneInfo(config.MEDCARE_TIMEZONE))
    counts = Counter()
    closed = 0
    skipped_past_window = 0
    try:
        async with get_pool().acquire() as conn, conn.transaction():
            # Brief demo-only table locks prevent a new task/request appearing between the
            # busy check and reset. NOWAIT refuses concurrent writers instead of deadlocking
            # with their different lock orders. Actual dose and stock changes use row locks.
            await conn.execute("LOCK TABLE reachy_task, dose_confirmation IN SHARE ROW EXCLUSIVE MODE NOWAIT")
            if await conn.fetch(TASKS_SQL, u_id):
                raise HTTPException(409, "dose_task_running")
            confirmations = await conn.fetch(CONFIRMATIONS_SQL, u_id, start, start + timedelta(days=1))
            # Lock evidence before intake, as the global monitored-undo endpoint does.
            await conn.fetch(
                "SELECT e.event_id FROM monitor_event e JOIN intake i ON i.intk_id = e.intk_id "
                "JOIN medication m ON m.med_id = i.med_id WHERE " + SCOPE_SQL
                + " AND e.u_id = $1 AND e.outcome = 'taken' FOR UPDATE OF e NOWAIT",
                u_id, start, start + timedelta(days=1))
            doses = await conn.fetch(DOSES_SQL, u_id, start, start + timedelta(days=1))
            eligible = [row for row in doses if not _past_window(row, now)]
            skipped_past_window = len(doses) - len(eligible)
            doses = eligible
            ids = [row["intk_id"] for row in doses]
            # Requests containing only expired doses stay untouched. A request spanning
            # resettable and excluded doses still refuses atomically, as before.
            confirmations = [row for row in confirmations if set(row["intk_ids"]).intersection(ids)]
            # Do not strand a yesterday/inactive dose in a shared family request, or
            # silently change a dose outside the scope the patient confirmed.
            if any(not set(row["intk_ids"]).issubset(ids) for row in confirmations):
                raise HTTPException(409, "confirmation_spans_other_doses")
            require_idle(u_id)
            for row in doses:
                counts[row["intake_stats"]] += 1
                if row["intake_stats"] == "taken":
                    await conn.execute(
                        "UPDATE medication SET pills_remaining = pills_remaining + COALESCE($3::numeric, 1) "
                        "WHERE med_id = $2 AND u_id = $1", u_id, row["med_id"], row["units_taken"])
            for row in confirmations:
                await conn.execute(
                    "UPDATE dose_confirmation SET resolution = 'expired', resolved_at = $3, resolved_by = NULL "
                    "WHERE confirmation_id = $2 AND u_id = $1", u_id, row["confirmation_id"], now)
                closed += 1
            if ids:
                await conn.execute(
                    "UPDATE monitor_event SET outcome = 'rejected', corrected_at = $3 "
                    "WHERE u_id = $1 AND intk_id = ANY($2::int[]) AND outcome = 'taken'", u_id, ids, now)
                # Preserve notification status and both reminder counters: resetting a
                # demo must not replay sent reminders or suppress normal missed alerts.
                # Past-window rows and already-pending rows are never changed.
                await conn.execute(
                    "UPDATE intake SET intake_stats = 'pending', actual_intake_time = NULL, units_taken = NULL, "
                    "detection_confidence = NULL, detection_method = NULL, emot_id = NULL, taken_notified = FALSE "
                    "WHERE u_id = $1 AND intk_id = ANY($2::int[])",
                    u_id, ids)
            require_idle(u_id)
    except Exception as exc:
        if getattr(exc, "sqlstate", None) in ("55P03", "40P01"):
            raise HTTPException(409, "dose_reset_busy") from exc
        raise
    result = {"reset": sum(counts.values()), "by_status": dict(counts), "confirmations_closed": closed,
              "skipped_past_window": skipped_past_window}
    log.info("demo dose reset: reset=%d taken=%d pending_confirmation=%d skipped=%d missed=%d confirmations_closed=%d skipped_past_window=%d",
             result["reset"], *(counts[status] for status in STATUSES), closed, skipped_past_window)
    return result
