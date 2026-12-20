"""Keeps the doses of every running medicine schedule.HORIZON_DAYS days ahead: every night, and right after each start.

Saving, editing, renewing and restarting a medicine make its doses for the next 30 days
(api_medications._generate_intake_schedule), and until 20 Dec 2026 nothing made more: a medicine without a last day went
silent 30 days after it was last saved, without a word to anybody. The reminders, 小慈's visits and the missed-dose alerts
all start from these rows.

That same function still decides which doses there are. This job asks it only for the time after a medicine's last row:
- a dose that somebody skipped or took early stays as it is;
- two runs never make a dose twice (the medicine's row is locked first, as saving and stopping it do);
- after a long switch-off, or a sleep in the middle of a run, the doses go on from now, with none in the past to be
  reported as missed.
Left alone: a stopped medicine, one without dose times, a course after its last day, an account that is closed or has
withdrawn its core consent, and the demo medicine (its doses come from its button, which also deletes them).
"""

import datetime
import logging
from zoneinfo import ZoneInfo

from app import startup_report
from app.config import MEDCARE_TIMEZONE
from app.database import get_pool
from app.routers import api_medications
from app.routers.api_reachy import DEMO_MEDICINE
from app.services import consent_service, schedule

log = logging.getLogger(__name__)
_TZ = ZoneInfo(MEDCARE_TIMEZONE)

# The safety net: a running medicine with dose times and no dose this week is a fault, never a plan.
SILENT_DAYS = 7
RUNNING_SQL = (
    'SELECT m.med_id, m.u_id, m.schedule_time, m.use_before FROM medication m JOIN "user" u ON u.u_id = m.u_id '
    f"WHERE {schedule.active_medicine_sql('m')} AND m.archived_at IS NULL AND u.user_active = TRUE "
    "AND m.prescription_meta->>'demo' IS DISTINCT FROM $1")
# The account before the medicine: deleting an account locks them in that order.
LOCK_SQL = RUNNING_SQL + " AND m.med_id = $2 FOR KEY SHARE OF u FOR UPDATE OF m"


async def keep_doses_ahead() -> None:
    """The job. Its result is the `doses` stage of the [STARTUP] report (GET /health is public, so counts only)."""
    try:
        ok, detail = await _run()
    except Exception as error:
        ok, detail = False, f"the doses could not be extended ({type(error).__name__})"
    startup_report.mark("doses", ok, detail)


async def _run() -> tuple[bool, str]:
    kept, added, extended, failed, silent = 0, 0, 0, [], []
    async with get_pool().acquire() as conn:
        med_ids = [row["med_id"] for row in await conn.fetch(RUNNING_SQL + " ORDER BY m.med_id", DEMO_MEDICINE)
                   if schedule.dose_times(row["schedule_time"])]
        for med_id in med_ids:
            try:
                result = await _extend(conn, med_id)
            except Exception as error:   # the others still get theirs
                failed.append(med_id)
                log.error("medicine %d: its doses could not be extended (%s)", med_id, type(error).__name__)
                continue
            if result is None:
                continue
            count, is_silent = result
            kept += 1
            added += count
            extended += count > 0
            if is_silent:
                silent.append(med_id)
    detail = (f"{kept} medicine(s) with dose times kept {schedule.HORIZON_DAYS} days ahead, "
              f"{added} dose(s) added to {extended}")
    if failed:
        detail += f"; {len(failed)} could not be extended"
    if silent:
        log.error("medicine(s) %s: dose times but no dose in the next %d days, so nobody is reminded",
                  ", ".join(map(str, silent)), SILENT_DAYS)
        detail += (f"; {len(silent)} medicine(s) with dose times have no dose in the next {SILENT_DAYS} days, so "
                   "nobody is reminded")
    return not failed and not silent, detail


async def _withdrew(conn, u_id: int) -> bool:
    """Only an explicit no: an account that has yet to agree to new terms keeps its reminders."""
    return (await consent_service.fetch_state(conn, u_id)).get("core", {}).get("granted") is False


async def _extend(conn, med_id: int) -> tuple[int, bool] | None:
    """How many doses were added, and whether the medicine is silent all the same; None: it is to be left alone.

    One short transaction. Only the locks can take long to come, so the consent and the clock are read once they are
    held. The account's row is not locked against a withdrawal (memory.lock_user's FOR UPDATE does that): whoever saves
    a medicine or records a dose holds the medicine first and then needs the account, and the two would stop each other.
    A withdrawal after this read is one that came after the doses were made, as on any other day."""
    async with conn.transaction():
        medicine = await conn.fetchrow(LOCK_SQL, DEMO_MEDICINE, med_id)
        if medicine is None or await _withdrew(conn, medicine["u_id"]):   # or stopped since the list was read
            return None
        last = await conn.fetchval("SELECT MAX(intake_time_stamp) FROM intake WHERE u_id = $1 AND med_id = $2",
                                   medicine["u_id"], med_id)
        now = schedule.current_time().astimezone(_TZ)
        added = await api_medications._generate_intake_schedule(
            conn, med_id, medicine["u_id"], schedule.load(medicine["schedule_time"]), medicine["use_before"],
            start_at=now, after=last)
        return added, await _silent(conn, medicine, now)


async def _silent(conn, medicine, now: datetime.datetime) -> bool:
    """The medicine's own times ask for a dose within SILENT_DAYS, and there is no row for any (in whatever status)."""
    until = now + datetime.timedelta(days=SILENT_DAYS)
    planned = schedule.occurrences(medicine["schedule_time"], now, until=schedule.parse_date(medicine["use_before"]),
                                   horizon_days=SILENT_DAYS + 1)
    return any(moment <= until for moment in planned) and not await conn.fetchval(
        "SELECT EXISTS (SELECT 1 FROM intake WHERE u_id = $1 AND med_id = $2 AND intake_time_stamp > $3 "
        "AND intake_time_stamp <= $4)", medicine["u_id"], medicine["med_id"], now, until)
