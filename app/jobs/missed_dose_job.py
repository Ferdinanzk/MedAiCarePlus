import logging
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from app.config import MEDCARE_TIMEZONE
from app.database import get_pool
from app.services.reminder_settings import before_dose_due, reminder_sql
from app.services import dose_safety, dose_state, line_pause, outbox, schedule, visits
from app.services.line_service import missed_dose_alert_text
from app.services.reachy_tasks import HELD_SQL, meal_retry_waiting_sql

log = logging.getLogger(__name__)
_TZ = ZoneInfo(MEDCARE_TIMEZONE)

# Group size for intake time-slot bucketing. Intakes whose intake_time_stamp
# falls within the same 5-minute window for the same user are treated as one
# "slot" and a single LINE message is sent for the whole slot (per phase).
SLOT_WINDOW_MINUTES = schedule.SLOT_MINUTES
# A slot first seen more than this past its last retry was missed while the system was offline: the job runs every
# minute, so in normal operation it reaches each retry within a run or two.
OFFLINE_GRACE_SECONDS = 120
OFFLINE_NOTE = "（這段時間系統離線，沒能及時提醒您。）"
# When this process last finished a run of the job (None until its first one): the evidence that it was running.
_last_run_at: datetime | None = None


def _slot_key(intake_time: datetime) -> datetime:
    """Truncate an intake timestamp to the nearest SLOT_WINDOW_MINUTES boundary.

    All intakes within the same window for the same user get grouped together
    so a single LINE notification covers every pill in that meal/slot instead
    of one notification per pill.
    """
    minute = (intake_time.minute // SLOT_WINDOW_MINUTES) * SLOT_WINDOW_MINUTES
    return intake_time.replace(minute=minute, second=0, microsecond=0)


def _format_med_list(med_names: list[str]) -> str:
    """Render a numbered list of medication names for a grouped message."""
    if len(med_names) == 1:
        return med_names[0]
    return "\n".join(f"{i + 1}. {name}" for i, name in enumerate(med_names))


def _reminder_text(head: str, intro: str, closing: str, names: list[str], held: list[tuple]) -> str:
    """A patient reminder that asks for the doses overdose protection allows (`names`) and, for each dose it holds
    back (`held`: (name, refusal)), says why instead: never "please take it" for a dose the app and the robot would
    refuse, such as one already missed past halfway to the next ("don't make it up")."""
    lines = [head]
    if names:
        lines += [intro, _format_med_list(names), closing]
    lines += [f"⚠️ {name}：{dose_safety.reply_text(refused, 'zh-TW')}" for name, refused in held]
    return "\n".join(lines)


def active_visit_sql(dose: str) -> str:
    """A robot currently holds this dose; a lapsed lease holds nothing."""
    return (f"EXISTS (SELECT 1 FROM reachy_task visit WHERE visit.u_id = {dose}.u_id "
            f"AND visit.status IN {HELD_SQL} AND visit.lease_until > NOW() "
            f"AND {dose}.intk_id = ANY(visit.intk_ids))")


def waiting_visit_sql(dose: str) -> str:
    """Family was told about absence; this dose waits for the patient's name call."""
    return (f"EXISTS (SELECT 1 FROM reachy_task visit WHERE visit.u_id = {dose}.u_id "
            "AND visit.detail->>'demo_waiting' = 'true' "
            f"AND {dose}.intk_id = ANY(visit.intk_ids))")


async def check_missed_doses():
    """
    Called every 1 minute.
    Handles (grouped by (u_id, 5-minute time-slot) so multiple pills in the
    same slot produce ONE notification, not one per pill):
    1. Upcoming reminders (remind_before_minutes before the dose's own time, not its slot's) -> category user.
    2. Overdue retry warnings (+10, +20, etc. mins after slot_time) -> category user.
    3. Final missed alerts (after max retries) -> category user & category family.
    """
    global _last_run_at
    pool = get_pool()
    now = datetime.now(timezone.utc)
    previous_run = _last_run_at

    async with pool.acquire() as conn:
        rows = await conn.fetch(
            f"""
            SELECT i.intk_id AS id, i.u_id, i.intake_time_stamp,
                   i.reminder_sent,
                   i.missed_reminders_sent, m.med_id, m.med_name,
                   u.name AS patient_name, u.line_id AS patient_line_id,
                   {reminder_sql('remind_before_minutes', 'ns')} AS remind_before_minutes,
                   {reminder_sql('remind_after_minutes', 'ns')} AS remind_after_minutes,
                   {reminder_sql('remind_after_retries', 'ns')} AS remind_after_retries,
                   COALESCE(ns.notify_family_on_missed, TRUE) AS notify_family_on_missed,
                   {meal_retry_waiting_sql('i')} AS meal_retry_waiting,
                   {active_visit_sql('i')} AS active_visit,
                   {waiting_visit_sql('i')} AS waiting_visit
            FROM intake i
            JOIN medication m ON m.med_id = i.med_id
            JOIN "user" u ON u.u_id = i.u_id
            LEFT JOIN notification_settings ns ON ns.u_id = i.u_id
            WHERE i.intake_stats = 'pending' AND m.is_active = TRUE
            """
        )

        if not rows:
            _last_run_at = now
            return

        # --- Group intakes by (u_id, 5-minute slot) ---
        # For each group we track:
        #   - the list of rows in the group
        #   - the bucket's med_id list (for the grouped message)
        #   - aggregated reminder_sent / missed_reminders_sent flags
        groups: dict[tuple, list] = defaultdict(list)
        for r in rows:
            slot = _slot_key(r["intake_time_stamp"])
            groups[(r["u_id"], slot)].append(r)

        # Cache verified family contacts per user so we only fetch them once
        # (per group) instead of once per intake.
        family_cache: dict[int, list] = {}

        for (u_id, slot_time), group_rows in groups.items():
            intk_ids = [r["id"] for r in group_rows]
            # Quick fix 4 of 20 Oct 2026: a dose a meal retry waits for (meal_retry_waiting_sql: Reachy comes back
            # after the patient said they had not eaten yet) gets no reminder, robot retry or missed mark of this
            # job's own until the meal retry has run, or until the companion chat after it. Its retries are still
            # counted with the slot's (the flags below cover every dose of the slot), so afterwards the job goes on
            # where the slot's timeline is: the missed alerts once its last retry has passed, never a burst of late
            # "please take it" texts.
            due_rows = [r for r in group_rows if not r["meal_retry_waiting"] and not r["active_visit"]
                        and not r["waiting_visit"]]
            # Active visits share this hold: once released, resume at the slot's current time.
            due_ids = [r["id"] for r in due_rows]
            med_names = [r["med_name"] for r in due_rows]
            # The slot's first dose as the patient set it (07:09, not the slot's 07:05); None: only Take Now doses,
            # which get no reminder before them.
            dose_time = min((r["intake_time_stamp"] for r in group_rows
                             if not dose_safety.is_ad_hoc(r["intake_time_stamp"])), default=None)
            # The patient's clock: the database hands times back in UTC ("14:00" was sent for the 22:00 dose).
            local_slot = (dose_time or slot_time).astimezone(_TZ)
            slot_label = local_slot.strftime("%H:%M")

            # The per-group settings (assume they are uniform across the group
            # since the group is one user; just read from the first row).
            first = group_rows[0]
            remind_before_minutes = first["remind_before_minutes"]
            remind_after_minutes = first["remind_after_minutes"]
            remind_after_secs = remind_after_minutes * 60
            remind_after_retries = first["remind_after_retries"]
            notify_family_on_missed = first["notify_family_on_missed"]
            patient_line_id = first["patient_line_id"]
            patient_name = first["patient_name"]
            key = f"dose_slot:{u_id}:{slot_time.isoformat()}"

            # Group-level reminder state: a reminder has been sent for the
            # group if it has been sent for EVERY intake in the group.
            all_reminder_sent = all(r["reminder_sent"] for r in group_rows)
            # Group-level retry counter: take the max across the group so
            # the group advances in lockstep through retries.
            group_retry_count = max(r["missed_reminders_sent"] for r in group_rows)

            time_since_slot = (now - slot_time).total_seconds()
            # After an outage (16 Oct 2026: the first run after the server came back sent the 18:05 and 18:25 slots,
            # about 4.5 h late, a "(10m) please take it as soon as possible" text, a robot task and, in the same second,
            # the missed alerts), a slot this run first sees past its last retry gets only the missed alerts, which
            # say it was missed while the system was offline. The retry count alone is no evidence: a dose back from a
            # family confirmation ('not taken', or the request expired after 2 h) is 'pending' again with no retry
            # counted, because the job reads only 'pending' rows. So it is offline only when this process did not run
            # the job since the slot's first reminder was due (its first retry, or the missed alert with no retries).
            first_due = slot_time + timedelta(seconds=remind_after_secs if remind_after_retries > 0 else 0)
            missed_offline = (group_retry_count == 0 and
                              time_since_slot >= remind_after_retries * remind_after_secs + OFFLINE_GRACE_SECONDS and
                              (previous_run is None or previous_run < first_due))
            # Overdose protection, judged on this run's clock when a reminder goes out: the robot is sent for the
            # slot's doses it allows (the others' medicines don't keep it from the rest), and the patient's LINE
            # reminder asks only for those, saying why for each one held back. A remind-before longer than
            # DOSE_EARLY_MINUTES (possible only through the API) holds every dose back as not due: the LINE reminder
            # goes alone and the robot comes with the first overdue retry. The same holds for a dose only minutes
            # after the same medicine's previous one (due from halfway between them), one too soon after a dose taken
            # late, one over its daily maximum, and one missed past halfway to the next (never made up).
            async def protection_verdicts() -> tuple[list[int], list[str], list[tuple]]:
                if not due_rows:
                    return [], [], []
                verdicts = await dose_safety.verdicts(conn, u_id, due_ids, at=now)
                allowed = [r["id"] for r in due_rows if verdicts.get(r["id"]) is None]
                names = [r["med_name"] for r in due_rows if r["id"] in allowed]
                held = [(r["med_name"], verdicts[r["id"]]) for r in due_rows if verdicts.get(r["id"]) is not None]
                return allowed, names, held

            async def send_robot(allowed: list[int], reason: str) -> None:
                # In a savepoint: should a dose be refused after all (changed since the verdicts), the reminder flag
                # still commits and the rest of this run goes on; the robot is simply not sent.
                if not allowed:
                    return
                try:
                    async with conn.transaction():
                        await visits.send(conn, u_id, reason, allowed, now=now, slot=slot_time,
                                          until=visits.last_reminder_over(slot_time, remind_after_minutes,
                                                                         remind_after_retries))
                except schedule.DoseRefused as refused:
                    log.info("no robot for the %s slot of patient %s: dose %s refused (%s)", slot_label, u_id,
                             refused.intk_id, refused.detail)

            # --- 1. Upcoming Reminder (one message per slot) ---
            if (
                dose_time is not None
                and not all_reminder_sent
                and before_dose_due(remind_before_minutes, (dose_time - now).total_seconds(), remind_after_secs)
            ):
                async with conn.transaction():
                    allowed, names, held = await protection_verdicts()
                    if patient_line_id and due_rows:
                        msg = _reminder_text("🔔 用藥提醒", f"您預定於 {slot_label} 服用以下藥物：", "請準時服用。",
                                             names, held)
                        await outbox.enqueue_text(
                            conn, u_id=u_id, recipient_line_id=patient_line_id, text=msg, kind=line_pause.MED_REMINDER,
                            dedupe_key=f"{key}:upcoming:{patient_line_id}")
                        # The app's own notice stays while LINE reminders are paused.
                        await conn.execute(
                            "INSERT INTO notification (u_id, category, type, message) "
                            "VALUES ($1, 'user', 'upcoming_reminder', $2)",
                            u_id,
                            f"Upcoming reminder for {slot_label} slot ({len(med_names)} med(s)): {', '.join(med_names)}",
                        )
                    # The reminder flag and the robot task commit together.
                    await conn.execute(
                        "UPDATE intake SET reminder_sent = TRUE WHERE intk_id = ANY($1::int[])",
                        intk_ids,
                    )
                    await send_robot(allowed, "dose_soon")

            # --- 2. Missed Warnings (one message per retry tick per slot) ---
            if time_since_slot > 0:
                if (
                    not missed_offline
                    and time_since_slot >= (group_retry_count + 1) * remind_after_secs
                    and group_retry_count < remind_after_retries
                ):
                    async with conn.transaction():
                        time_passed_mins = int((group_retry_count + 1) * remind_after_minutes)
                        allowed, names, held = await protection_verdicts()
                        if patient_line_id and due_rows:
                            msg = _reminder_text("⚠️ 逾時用藥提醒", f"您已逾時 {time_passed_mins} 分鐘未服用以下藥物：",
                                                 "請盡快服用。", names, held)
                            await outbox.enqueue_text(
                                conn, u_id=u_id, recipient_line_id=patient_line_id, text=msg, kind=line_pause.MED_REMINDER,
                                dedupe_key=f"{key}:retry:{group_retry_count + 1}:{patient_line_id}")
                            await conn.execute(
                                "INSERT INTO notification (u_id, category, type, message) "
                                "VALUES ($1, 'user', 'missed_reminder', $2)",
                                u_id,
                                f"Missed warning ({time_passed_mins}m) for {slot_label} slot ({len(med_names)} med(s)): {', '.join(med_names)}",
                            )
                        await conn.execute(
                            "UPDATE intake SET missed_reminders_sent = missed_reminders_sent + 1 "
                            "WHERE intk_id = ANY($1::int[])",
                            intk_ids,
                        )
                        await send_robot(allowed, "dose_late")

                # --- 3. Final Missed Alert (one per slot per recipient) ---
                waiting_ids = [r["id"] for r in group_rows if r["waiting_visit"]]
                if time_since_slot >= remind_after_retries * remind_after_secs and waiting_ids:
                    # Absence already notified family. Recheck the wait at write time;
                    # the dose can become missed at its normal time without another alert.
                    await dose_state.move(conn, u_id, waiting_ids, "missed_silently", only_if=(
                        f"{waiting_visit_sql('intake')} "
                        f"AND NOT {active_visit_sql('intake')} "
                        f"AND NOT {meal_retry_waiting_sql('intake')}"))
                if time_since_slot >= remind_after_retries * remind_after_secs and due_rows:
                    async with conn.transaction():
                        # The hold is read again as the doses are marked (review of quick fix 4): a meal retry that a robot
                        # report queued since this run's first query keeps its dose, which gets no missed mark or alert.
                        missed = set(await dose_state.move(conn, u_id, due_ids, "missed", only_if=(
                            f"NOT {active_visit_sql('intake')} "
                            f"AND NOT {waiting_visit_sql('intake')} "
                            f"AND NOT {meal_retry_waiting_sql('intake')}")))
                        if not missed:
                            continue
                        med_names = [r["med_name"] for r in due_rows if r["id"] in missed]
                        med_list_str = _format_med_list(med_names)

                        # Notify family contacts (one message per family member, listing
                        # all missed meds).
                        family_queued = 0
                        if notify_family_on_missed:
                            if u_id not in family_cache:
                                family_cache[u_id] = await conn.fetch(
                                    "SELECT line_id, name FROM family_contacts "
                                    "WHERE u_id = $1 AND notify_missed = TRUE AND verified = TRUE "
                                    "AND relationship IS DISTINCT FROM 'user'",
                                    u_id,
                                )
                            for contact in family_cache[u_id]:
                                if contact["line_id"]:
                                    queued = await outbox.enqueue_text(
                                        conn, u_id=u_id, recipient_line_id=contact["line_id"], kind="missed_alert",
                                        text=missed_dose_alert_text(patient_name, med_list_str,
                                                                   local_slot.strftime("%Y-%m-%d %H:%M"), missed_offline),
                                        dedupe_key=f"{key}:missed:{','.join(map(str, sorted(missed)))}:{contact['line_id']}")
                                    family_queued += queued
                                    if not queued:
                                        continue
                                    await conn.execute(
                                        "INSERT INTO notification (u_id, category, type, message) "
                                        "VALUES ($1, 'family', 'missed_alert', $2)",
                                        u_id,
                                        f"Missed alert for {slot_label} slot ({len(med_names)} med(s)) queued for family: {contact['name']}"
                                        + (" (missed while the system was offline)" if missed_offline else ""),
                                    )

                        # Notify patient (one message, listing all missed meds).
                        if patient_line_id:
                            msg = (
                                f"❌ 用藥未完成\n"
                                f"您已錯過 {slot_label} 的預定用藥\n"
                                + (f"{OFFLINE_NOTE}\n" if missed_offline else "") +
                                f"藥物：\n{med_list_str}\n"
                                f"時間：{local_slot.strftime('%Y-%m-%d %H:%M')}\n" +
                                ("系統已通知您的家人聯絡人。" if family_queued else "")
                            )
                            queued = await outbox.enqueue_text(
                                conn, u_id=u_id, recipient_line_id=patient_line_id, text=msg, kind=line_pause.OTHER,
                                dedupe_key=f"{key}:missed:{','.join(map(str, sorted(missed)))}:patient:{patient_line_id}")
                            if queued:
                                await conn.execute(
                                    "INSERT INTO notification (u_id, category, type, message) "
                                    "VALUES ($1, 'user', 'missed_alert', $2)",
                                    u_id,
                                    f"Missed dose final alert for {slot_label} slot ({len(med_names)} med(s)): {', '.join(med_names)}"
                                    + (" (missed while the system was offline)" if missed_offline else ""),
                                )

    _last_run_at = now   # only a run that finished: one that failed (the database down) is no evidence
