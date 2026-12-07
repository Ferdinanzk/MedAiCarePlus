"""The background jobs against a real PostgreSQL (opt-in: RUN_DEMO_DB_TESTS=1 and DATABASE_URL of a throwaway database
with sql/init.sql loaded; never the live one). Written after the flow test of 4 Dec 2026."""

import asyncio
import os
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest

from app.jobs import emotion_alert_job, missed_dose_job
from app.services import after_chat, emotion_alert, reachy_tasks

pytestmark = pytest.mark.skipif(os.getenv("RUN_DEMO_DB_TESTS") != "1", reason="isolated PostgreSQL check is opt-in")


class Conn:
    """One real connection; `after_first_fetch` runs once, right after the job has chosen its doses."""

    def __init__(self, conn, after_first_fetch=None):
        self._conn, self._after = conn, after_first_fetch

    def __getattr__(self, name):
        return getattr(self._conn, name)

    async def fetch(self, *args):
        rows = await self._conn.fetch(*args)
        if self._after is not None:
            after, self._after = self._after, None
            await after(self._conn)
        return rows


class Pool:
    def __init__(self, conn):
        self.conn = conn

    @asynccontextmanager
    async def acquire(self):
        yield self.conn


@asynccontextmanager
async def patient(monkeypatch, after_first_fetch=None):
    import asyncpg
    conn = await asyncpg.connect(os.environ["DATABASE_URL"])
    tx = conn.transaction()
    await tx.start()   # rolled back: the tests leave nothing behind
    try:
        await conn.execute("DELETE FROM intake; DELETE FROM emotion; DELETE FROM notification_outbox")
        u_id = await conn.fetchval(
            'INSERT INTO "user" (name, email, face_label, line_id) VALUES ($1, $2, $3, $4) RETURNING u_id',
            "Amy", f"{uuid.uuid4()}@example.com", str(uuid.uuid4()), "U-patient")
        await conn.execute(
            "INSERT INTO family_contacts (u_id, name, relationship, line_id, verified, notify_missed, notify_emotion) "
            "VALUES ($1, 'Ben', 'family', 'U-family', TRUE, TRUE, TRUE)", u_id)
        med_id = await conn.fetchval(
            "INSERT INTO medication (u_id, med_name, schedule_time, pill_prescribed, is_active) "
            "VALUES ($1, 'Acetal', '{}'::jsonb, 30, TRUE) RETURNING med_id", u_id)
        pool = Pool(Conn(conn, after_first_fetch))
        for job in (missed_dose_job, emotion_alert_job):
            monkeypatch.setattr(job, "get_pool", lambda: pool)
        yield conn, u_id, med_id
    finally:
        await tx.rollback()
        await conn.close()


async def overdue_dose(conn, u_id, med_id):
    """A dose whose last reminder has passed: the next run of the job would mark it missed."""
    return await conn.fetchval(
        "INSERT INTO intake (u_id, med_id, intake_time_stamp, intake_stats, missed_reminders_sent, reminder_sent) "
        "VALUES ($1, $2, $3, 'pending', 3, TRUE) RETURNING intk_id",
        u_id, med_id, datetime.now(timezone.utc) - timedelta(minutes=35))


async def messages(conn, kind):
    return [row["recipient_line_id"] for row in await conn.fetch(
        "SELECT recipient_line_id FROM notification_outbox WHERE kind = $1 ORDER BY recipient_line_id", kind)]


@pytest.mark.parametrize("lease, stats, alerted", [("10 minutes", "pending", []), ("-1 minutes", "missed", ["U-family"])])
def test_a_dose_is_left_alone_while_the_robot_is_on_it(monkeypatch, lease, stats, alerted):
    """4 Dec 2026 15:55:29: family got a missed alert while the robot was asking for that very dose."""
    async def scenario():
        async with patient(monkeypatch) as (conn, u_id, med_id):
            dose = await overdue_dose(conn, u_id, med_id)
            await conn.execute(
                "INSERT INTO reachy_task (task_id, u_id, slot_time, intk_ids, reason, status, expires_at, lease_until) "
                "VALUES ($1, $2, NOW(), $3, 'manual', 'in_progress', NOW() + INTERVAL '1 hour', NOW() + $4::text::interval)",
                uuid.uuid4(), u_id, [dose], lease)
            await missed_dose_job.check_missed_doses()
            assert await conn.fetchval("SELECT intake_stats FROM intake WHERE intk_id = $1", dose) == stats
            assert await messages(conn, "missed_alert") == alerted
    asyncio.run(scenario())


def test_a_dose_taken_while_the_job_runs_stays_taken(monkeypatch):
    async def take(conn):
        await conn.execute("UPDATE intake SET intake_stats = 'taken', actual_intake_time = NOW()")

    async def scenario():
        async with patient(monkeypatch, after_first_fetch=take) as (conn, u_id, med_id):
            dose = await overdue_dose(conn, u_id, med_id)
            await missed_dose_job.check_missed_doses()
            assert await conn.fetchval("SELECT intake_stats FROM intake WHERE intk_id = $1", dose) == "taken"
            assert await messages(conn, "missed_alert") == []
    asyncio.run(scenario())


@pytest.mark.parametrize("minutes, stats", [(-3, "pending"), (11, "pending"), (35, "missed")])
def test_absence_waiting_for_name_call_is_silent_at_every_job_phase(monkeypatch, minutes, stats):
    async def scenario():
        async with patient(monkeypatch) as (conn, u_id, med_id):
            now = datetime.now(timezone.utc)
            dose = await overdue_dose(conn, u_id, med_id)
            slot = (missed_dose_job._slot_key(now) + timedelta(minutes=5) if minutes < 0
                    else now - timedelta(minutes=minutes))
            await conn.execute("UPDATE intake SET intake_time_stamp=$2, reminder_sent=FALSE, "
                               "missed_reminders_sent=0 WHERE intk_id=$1", dose, slot)
            await conn.execute(
                "INSERT INTO reachy_task (task_id, u_id, slot_time, intk_ids, reason, status, expires_at, detail) "
                "VALUES ($1, $2, NOW(), $3, 'manual', 'not_found', NOW(), "
                "jsonb_build_object('demo_waiting', true, 'demo_waiting_ids', $3::int[]))",
                uuid.uuid4(), u_id, [dose])
            robot = AsyncMock()
            monkeypatch.setattr(reachy_tasks, "enqueue_reachy_task", robot)
            monkeypatch.setattr(missed_dose_job, "_last_run_at", now)
            for _ in range(2):
                await missed_dose_job.check_missed_doses()
            assert await conn.fetchval("SELECT intake_stats FROM intake WHERE intk_id=$1", dose) == stats
            assert await conn.fetchval("SELECT count(*) FROM notification_outbox WHERE u_id=$1", u_id) == 0
            assert await conn.fetchval("SELECT count(*) FROM notification WHERE u_id=$1", u_id) == 0
            assert await conn.fetchval("SELECT count(*) FROM reachy_task WHERE u_id=$1", u_id) == 1
            robot.assert_not_awaited()
    asyncio.run(scenario())


def test_absence_wait_only_silences_its_own_dose_in_a_shared_slot(monkeypatch):
    async def scenario():
        async with patient(monkeypatch) as (conn, u_id, med_id):
            waiting = await overdue_dose(conn, u_id, med_id)
            other = await overdue_dose(conn, u_id, med_id)
            await conn.execute("UPDATE intake SET intake_time_stamp=(SELECT intake_time_stamp FROM intake "
                               "WHERE intk_id=$1) WHERE intk_id=$2", waiting, other)
            await conn.execute(
                "INSERT INTO reachy_task (task_id, u_id, slot_time, intk_ids, reason, status, expires_at, detail) "
                "VALUES ($1, $2, NOW(), $3, 'manual', 'not_found', NOW(), '{\"demo_waiting\":true}')",
                uuid.uuid4(), u_id, [waiting])
            await missed_dose_job.check_missed_doses()
            assert await conn.fetchval("SELECT count(*) FROM intake WHERE intk_id=ANY($1::int[]) "
                                       "AND intake_stats='missed'", [waiting, other]) == 2
            alerts = await conn.fetch("SELECT dedupe_key,recipient_line_id FROM notification_outbox WHERE u_id=$1", u_id)
            assert sorted(r["recipient_line_id"] for r in alerts) == ["U-family", "U-patient"]
            assert all(f":missed:{other}:" in r["dedupe_key"] for r in alerts)
    asyncio.run(scenario())


def test_many_sad_readings_are_one_alert_per_person_in_two_hours(monkeypatch):
    async def scenario():
        async with patient(monkeypatch) as (conn, u_id, _):
            for minute in range(5):
                await conn.execute("INSERT INTO emotion (u_id, emotion_type, emotion_score, time_stamp) "
                                   "VALUES ($1, 'Sad', 0.9, NOW() - make_interval(mins => $2))", u_id, minute)
            await emotion_alert_job.check_negative_emotions()
            await emotion_alert_job.check_negative_emotions()
            assert await messages(conn, "emotion_alert") == ["U-family", "U-patient"]
    asyncio.run(scenario())


async def sad_reading(conn, u_id):
    return await conn.fetchval(
        "INSERT INTO emotion (u_id, emotion_type, emotion_score, time_stamp) "
        "VALUES ($1, 'Sad', 0.9, NOW()) RETURNING emot_id", u_id)


async def sad_chat(conn, u_id):
    async with conn.transaction():
        return await after_chat._notify_sad_mood(conn, u_id, str(uuid.uuid4()), "Amy", "en")


def test_face_alert_then_sad_chat_shares_the_cooldown(monkeypatch):
    async def scenario():
        async with patient(monkeypatch) as (conn, u_id, _):
            emot_id = await sad_reading(conn, u_id)
            await emotion_alert_job.check_negative_emotions()
            rows = await conn.fetch("SELECT dedupe_key FROM notification_outbox WHERE u_id=$1", u_id)
            assert {r["dedupe_key"] for r in rows} == {
                f"emotion:{u_id}:{emot_id}:U-family", f"emotion:{u_id}:{emot_id}:U-patient"}
            await conn.execute("UPDATE notification_outbox SET created_at = NOW() - INTERVAL '10 minutes'")
            assert await sad_chat(conn, u_id) == 0
            assert await messages(conn, "emotion_alert") == ["U-family", "U-patient"]
            assert await conn.fetchval(
                "SELECT count(*) FROM notification WHERE u_id=$1 AND category='family' AND type='emotion_alert'",
                u_id) == 1
    asyncio.run(scenario())


def test_sad_chats_share_two_hour_gap_then_can_alert_again(monkeypatch):
    async def scenario():
        async with patient(monkeypatch) as (conn, u_id, _):
            assert await sad_chat(conn, u_id) == 1   # absent settings row defaults to enabled
            await conn.execute("UPDATE notification_outbox SET created_at = NOW() - INTERVAL '10 minutes'")
            assert await sad_chat(conn, u_id) == 0
            await conn.execute("UPDATE notification_outbox SET created_at = NOW() - $1::interval",
                               emotion_alert.EMOTION_ALERT_GAP + timedelta(seconds=1))
            assert await sad_chat(conn, u_id) == 1
            assert await messages(conn, "emotion_alert") == ["U-family", "U-family"]
            assert await conn.fetchval(
                "SELECT count(*) FROM notification WHERE u_id=$1 AND type='emotion_alert'", u_id) == 2
    asyncio.run(scenario())


@pytest.mark.parametrize("reason", ["setting_off", "unverified", "opted_out", "self", "no_line"])
@pytest.mark.parametrize("source", ["face", "chat"])
def test_emotion_alert_family_preferences(monkeypatch, reason, source):
    async def scenario():
        async with patient(monkeypatch) as (conn, u_id, _):
            if reason == "setting_off":
                await conn.execute(
                    "INSERT INTO notification_settings (u_id, notify_family_on_bad_mood) VALUES ($1, FALSE) "
                    "ON CONFLICT (u_id) DO UPDATE SET notify_family_on_bad_mood=FALSE", u_id)
            else:
                change = {"unverified": "verified=FALSE", "opted_out": "notify_emotion=FALSE",
                          "self": "relationship='user'", "no_line": "line_id=NULL"}[reason]
                await conn.execute(f"UPDATE family_contacts SET {change} WHERE u_id=$1", u_id)
            if source == "face":
                await sad_reading(conn, u_id)
                await emotion_alert_job.check_negative_emotions()
                # The pre-existing patient copy is independent of family preferences.
                assert await messages(conn, "emotion_alert") == ["U-patient"]
            else:
                assert await sad_chat(conn, u_id) == 0
                assert await messages(conn, "emotion_alert") == []
            assert await conn.fetchval(
                "SELECT count(*) FROM notification WHERE u_id=$1 AND category='family'", u_id) == 0
    asyncio.run(scenario())


def test_cancelled_emotion_alert_does_not_start_a_cooldown(monkeypatch):
    async def scenario():
        async with patient(monkeypatch) as (conn, u_id, _):
            assert await sad_chat(conn, u_id) == 1
            await conn.execute("UPDATE notification_outbox SET status='cancelled' WHERE u_id=$1", u_id)
            assert await sad_chat(conn, u_id) == 1
    asyncio.run(scenario())
