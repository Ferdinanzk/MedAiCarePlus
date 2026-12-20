from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger
from datetime import datetime
import pytz

TZ_TAIPEI = pytz.timezone("Asia/Taipei")

scheduler = AsyncIOScheduler(timezone=TZ_TAIPEI)


def start_scheduler():
    from app.jobs.missed_dose_job import check_missed_doses
    from app.jobs.weekly_summary_job import send_weekly_summaries
    from app.jobs.refill_reminder_job import check_refill_reminders
    from app.jobs.emotion_alert_job import check_negative_emotions
    from app.jobs.taken_confirmation_job import check_taken_confirmations
    from app.jobs.reachy_task_job import run_reachy_task_maintenance
    from app.jobs.dose_confirmation_job import run_dose_confirmation_maintenance
    from app.jobs.conversation_retention_job import purge_old_transcripts
    from app.jobs.after_chat_job import run_after_chat_sweep
    from app.jobs.dose_horizon_job import keep_doses_ahead
    from app.services.dose_video import maintain as maintain_dose_videos
    from app.services.context_info import refresh as refresh_checkin_background
    from app.services.reminders import sweep as sweep_reminders
    from app.services.voice_lines import LINES_RETRY_MINUTES, retry_missing as retry_voice_lines

    scheduler.add_job(
        check_missed_doses,
        IntervalTrigger(minutes=1),
        id="missed_doses",
        replace_existing=True,
    )
    scheduler.add_job(
        check_taken_confirmations,
        IntervalTrigger(minutes=1),
        id="taken_confirmations",
        replace_existing=True,
    )
    scheduler.add_job(
        send_weekly_summaries,
        CronTrigger(day_of_week="sun", hour=9, minute=0),
        id="weekly_summary",
        replace_existing=True,
    )
    scheduler.add_job(
        check_refill_reminders,
        CronTrigger(hour=8, minute=0),
        id="refill_reminder",
        replace_existing=True,
    )
    scheduler.add_job(
        check_negative_emotions,
        IntervalTrigger(minutes=30),
        id="emotion_alerts",
        replace_existing=True,
    )
    scheduler.add_job(
        run_reachy_task_maintenance,
        IntervalTrigger(minutes=1),
        id="reachy_tasks",
        replace_existing=True,
    )
    scheduler.add_job(
        run_dose_confirmation_maintenance,
        IntervalTrigger(minutes=1),
        id="dose_confirmations",
        replace_existing=True,
    )
    scheduler.add_job(
        purge_old_transcripts,
        CronTrigger(hour=3, minute=30),
        id="conversation_retention",
        replace_existing=True,
    )
    scheduler.add_job(   # deletes finished clips, then sends clips kept unsent for lack of a public link
        maintain_dose_videos,
        IntervalTrigger(minutes=2),
        id="dose_videos",
        replace_existing=True,
        max_instances=1,
    )
    # Closes abandoned check-ins and runs post-chat work (summary, risk backstop, memory) that /end missed.
    scheduler.add_job(
        run_after_chat_sweep,
        IntervalTrigger(minutes=5),
        id="after_chat_sweep",
        replace_existing=True,
        max_instances=1,
    )
    # A plain function, so it runs in a worker thread; next_run_time also runs it once right after startup. No misfire
    # limit: with APScheduler's default of 1 s, a startup that keeps the event loop busy longer skipped that first
    # run, leaving no weather for 30 minutes.
    scheduler.add_job(
        refresh_checkin_background,
        IntervalTrigger(minutes=30),
        id="checkin_background",
        replace_existing=True,
        max_instances=1,
        next_run_time=datetime.now(TZ_TAIPEI),
        misfire_grace_time=None,
        coalesce=True,
    )
    scheduler.add_job(   # the reminders' safety net: re-arm what a restart lost, fire what is due (services/reminders.py)
        sweep_reminders,
        IntervalTrigger(minutes=1),
        id="reminders",
        replace_existing=True,
        max_instances=1,
        misfire_grace_time=None,
        coalesce=True,
    )
    scheduler.add_job(   # Reachy's own lines in the live voice: the fixed ones still missing are rendered again
        retry_voice_lines,
        IntervalTrigger(minutes=LINES_RETRY_MINUTES),
        id="voice_lines",
        replace_existing=True,
        max_instances=1,
        misfire_grace_time=None,
        coalesce=True,
    )
    # The doses are made 30 days ahead, so one night without this job does no harm; the first run comes right after the
    # start, because the laptop is often off at night, and a run that comes late still runs, once.
    scheduler.add_job(
        keep_doses_ahead,
        CronTrigger(hour=3, minute=45, timezone=TZ_TAIPEI),
        id="dose_horizon",
        replace_existing=True,
        max_instances=1,
        next_run_time=datetime.now(TZ_TAIPEI),
        misfire_grace_time=None,
        coalesce=True,
    )
    scheduler.start()
    print(f"[Scheduler] Started at {datetime.now(TZ_TAIPEI)}")


def stop_scheduler():
    scheduler.shutdown()
