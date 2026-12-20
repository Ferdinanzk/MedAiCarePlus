"""The doses of every running medicine stay 30 days ahead (app/jobs/dose_horizon_job.py).

Until 20 Dec 2026 they were made once, when the medicine was saved: 30 days later the reminders, 小慈's visits and the
missed-dose alerts of a medicine without a last day stopped without a word. The database tests are opt-in
(RUN_DEMO_DB_TESTS=1 and DATABASE_URL of a throwaway database with sql/init.sql loaded; never the live one)."""

import ast
import asyncio
import datetime
import json
import logging
import os
import re
import sys
import types
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

_asyncpg_stub = types.ModuleType("asyncpg")
_asyncpg_stub.Pool = object
sys.modules.setdefault("asyncpg", _asyncpg_stub)

from app import startup_report
from app.jobs import dose_horizon_job
from app.routers import api_medications, api_reachy
from app.services import schedule

TZ = ZoneInfo("Asia/Taipei")
DAY = datetime.timedelta(days=1)
ALL_DAYS = (1, 2, 3, 4, 5, 6, 7)
TWICE = {"morning": True, "night": True}          # 08:00 and 20:00
SAVED = datetime.datetime(2026, 12, 1, 10, 0, tzinfo=TZ)   # after the morning dose; the days cross two month ends

db_only = pytest.mark.skipif(os.getenv("RUN_DEMO_DB_TESTS") != "1", reason="isolated PostgreSQL check is opt-in")


def at_night(day: datetime.datetime) -> datetime.datetime:
    """When the daily run goes."""
    return day.replace(hour=3, minute=45, second=0, microsecond=0)


def plan(after, last_day, times=("08:00", "20:00"), weekdays=ALL_DAYS) -> list[datetime.datetime]:
    """What the patient should be reminded of, worked out here without the app's rule."""
    doses, day = [], after.date()
    while day <= last_day:
        for text in times:
            hour, minute = map(int, text.split(":"))
            moment = datetime.datetime(day.year, day.month, day.day, hour, minute, tzinfo=TZ)
            if moment > after and day.isoweekday() in weekdays:
                doses.append(moment)
        day += DAY
    return doses


# The database's clock is the test's too: these functions stand before PostgreSQL's own in the search path. now() is the
# moment a transaction began, so it stays behind when the time moves on during a wait.
CLOCK_SQL = """
DROP SCHEMA IF EXISTS test_clock CASCADE;
CREATE SCHEMA test_clock;
CREATE TABLE test_clock.hands (began timestamptz NOT NULL, moment timestamptz NOT NULL);
INSERT INTO test_clock.hands VALUES (pg_catalog.now(), pg_catalog.now());
CREATE FUNCTION test_clock.now() RETURNS timestamptz LANGUAGE sql AS 'SELECT began FROM test_clock.hands';
CREATE FUNCTION test_clock.clock_timestamp() RETURNS timestamptz LANGUAGE sql AS 'SELECT moment FROM test_clock.hands';
"""


class Home:
    """One throwaway database with one patient, and one clock for the app and the database."""

    def __init__(self, pool, u_id):
        self.pool, self.u_id, self.now = pool, u_id, None

    async def at(self, moment: datetime.datetime) -> None:
        self.now = moment
        await self.execute("UPDATE test_clock.hands SET began = $1, moment = $1", moment)

    async def time_passes(self, until: datetime.datetime) -> None:
        """While a transaction is open: the laptop slept."""
        self.now = until
        await self.execute("UPDATE test_clock.hands SET moment = $1", until)

    async def run(self, now: datetime.datetime) -> None:
        await self.at(now)
        await dose_horizon_job.keep_doses_ahead()

    @asynccontextmanager
    async def a_run_waiting_for(self, med_id, now: datetime.datetime):
        """The run has read its list and waits for this medicine, which somebody is editing."""
        await self.at(now)
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute("SELECT 1 FROM medication WHERE med_id = $1 FOR UPDATE", med_id)
                run = asyncio.create_task(dose_horizon_job.keep_doses_ahead())
                await asyncio.sleep(0.5)
                assert not run.done()
                yield conn
            await run

    @property
    def user(self):
        return {"u_id": self.u_id}

    async def save(self, times=TWICE, u_id=None, **fields) -> int:
        payload = api_medications.MedicationPayload(name="Testamol", total_pills=90, schedule_time=times, **fields)
        return (await api_medications.create_medication(payload, {"u_id": u_id or self.u_id}))["id"]

    async def edit(self, med_id, times=TWICE, **fields) -> None:
        payload = api_medications.MedicationPayload(name="Testamol", total_pills=90, schedule_time=times, **fields)
        assert (await api_medications.update_medication(med_id, payload, self.user))["id"] == med_id

    async def days(self, first: datetime.datetime, count: int) -> datetime.datetime:
        """The daily run, `count` nights from the one after `first`; returns the last run's moment."""
        for night in range(1, count + 1):
            now = at_night(first + night * DAY)
            await self.run(now)
        return now

    async def doses(self, med_id, status=None) -> list[datetime.datetime]:
        rows = await self.pool.fetch(
            "SELECT intake_time_stamp AS at FROM intake WHERE med_id = $1 AND ($2::text IS NULL OR intake_stats = $2) "
            "ORDER BY 1", med_id, status)
        return [row["at"].astimezone(TZ) for row in rows]

    async def execute(self, *args):
        return await self.pool.execute(*args)


@asynccontextmanager
async def home(monkeypatch):
    import asyncpg
    pool = await asyncpg.create_pool(os.environ["DATABASE_URL"], min_size=2, max_size=4,
                                     server_settings={"search_path": "test_clock, pg_catalog, public"})
    await pool.execute(CLOCK_SQL)
    u_id = await pool.fetchval('INSERT INTO "user" (name, face_label) VALUES ($1, $2) RETURNING u_id',
                               "Amy", str(uuid.uuid4()))
    here = Home(pool, u_id)
    await here.at(SAVED)
    generate = api_medications._generate_intake_schedule

    async def on_the_test_clock(*args, start_at=None, **kwargs):
        return await generate(*args, start_at=start_at or here.now, **kwargs)

    monkeypatch.setattr(api_medications, "_generate_intake_schedule", on_the_test_clock)
    monkeypatch.setattr(schedule, "_now", lambda: here.now)
    for module in (api_medications, dose_horizon_job):
        monkeypatch.setattr(module, "get_pool", lambda: pool, raising=False)
    startup_report.begin()
    try:
        yield here
    finally:
        await pool.execute('DELETE FROM "user" WHERE u_id >= $1', u_id)   # its medicines and doses go with it
        await pool.execute("DROP SCHEMA test_clock CASCADE")
        startup_report._report.clear()
        await pool.close()


def play(monkeypatch, scenario) -> None:
    async def run():
        async with home(monkeypatch) as here:
            await scenario(here)
    asyncio.run(run())


def stage() -> dict:
    return startup_report.summary()["stages"]["doses"]


# ── the bug ─────────────────────────────────────────────────────────────────

@db_only
def test_a_medicine_without_an_end_goes_on_after_31_days_and_over_month_ends(monkeypatch):
    async def scenario(here):
        med_id = await here.save()
        assert await here.doses(med_id) == plan(SAVED, datetime.date(2026, 12, 30))   # what saving makes: 30 days
        await here.days(SAVED, 31)
        ahead = await here.doses(med_id)
        assert [d for d in ahead if d.date() == datetime.date(2027, 1, 2)] == plan(
            SAVED.replace(year=2027, month=1, day=2, hour=0), datetime.date(2027, 1, 2))
        now = await here.days(SAVED, 100)   # over the ends of December, January, February and March
        doses = await here.doses(med_id)
        assert doses == plan(SAVED, (now + 29 * DAY).date()) and len(doses) == len(set(doses))
        assert doses == await here.doses(med_id, "pending")
    play(monkeypatch, scenario)


@db_only
def test_a_run_adds_only_the_days_that_are_missing_and_says_so_in_one_line(monkeypatch, caplog):
    async def scenario(here):
        med_id = await here.save()
        needed = await here.save(None, prescription_meta={"as_needed": True})
        with caplog.at_level(logging.INFO, logger="app"):
            caplog.clear()
            await here.run(at_night(SAVED + 3 * DAY))
        assert (await here.doses(med_id))[-6:] == plan(datetime.datetime(2026, 12, 31, tzinfo=TZ),
                                                       datetime.date(2027, 1, 2))
        assert await here.doses(needed) == []
        lines = [record for record in caplog.records if record.name.startswith("app")]
        assert len(lines) == 1 and lines[0].levelno == logging.INFO
        assert "1 medicine(s) with dose times" in lines[0].message and "6 dose(s) added to 1" in lines[0].message
        assert stage()["ok"]
        await here.run(at_night(SAVED + 3 * DAY) + datetime.timedelta(hours=9))
        assert "0 dose(s) added to 0" in stage()["detail"]   # a second start on the same day finds nothing to do
    play(monkeypatch, scenario)


# ── it agrees with every way the doses are changed ──────────────────────────

@db_only
def test_an_edit_on_day_20_is_what_goes_on(monkeypatch):
    async def scenario(here):
        today = SAVED + 20 * DAY
        med_id = await here.save()
        await here.days(SAVED, 20)
        before = [d for d in await here.doses(med_id) if d <= today]
        await here.at(today)
        await here.edit(med_id, {"custom_times": ["09:30"], "weekdays": [1, 2, 3, 4, 5]})
        now = await here.days(today, 40)
        assert await here.doses(med_id) == before + plan(today, (now + 29 * DAY).date(), ("09:30",), (1, 2, 3, 4, 5))
    play(monkeypatch, scenario)


@db_only
def test_weekdays_are_kept(monkeypatch):
    async def scenario(here):
        med_id = await here.save({"night": True, "weekdays": [1, 4]})
        once_a_week = await here.save({"morning": True, "weekdays": [2]})
        now = await here.days(SAVED, 45)
        until = (now + 29 * DAY).date()
        assert await here.doses(med_id) == plan(SAVED, until, ("20:00",), (1, 4))
        assert await here.doses(once_a_week) == plan(SAVED, until, ("08:00",), (2,))
        assert stage()["ok"]
    play(monkeypatch, scenario)


@db_only
@pytest.mark.parametrize("last_day", ["2027-01-10", "116年01月10日"])
def test_the_last_day_ends_a_course_and_that_is_no_error(monkeypatch, last_day):
    async def scenario(here):
        med_id = await here.save(use_before=last_day)
        await here.days(SAVED, 60)
        assert await here.doses(med_id) == plan(SAVED, datetime.date(2027, 1, 10))
        assert stage()["ok"]
    play(monkeypatch, scenario)


@db_only
def test_a_stopped_medicine_gets_nothing_until_it_is_started_again(monkeypatch):
    async def scenario(here):
        today = SAVED + 10 * DAY
        med_id = await here.save()
        await here.days(SAVED, 10)
        await here.at(today)
        await api_medications.archive_medication(med_id, here.user)
        stopped = await here.doses(med_id)
        assert stopped == [d for d in plan(SAVED, today.date()) if d <= today]
        await here.days(today, 35)
        assert await here.doses(med_id) == stopped and stage()["ok"]
        again = today + 36 * DAY
        await here.at(again)
        await api_medications.reactivate_medication(med_id, here.user)
        now = await here.days(again, 40)
        assert await here.doses(med_id) == stopped + plan(again, (now + 29 * DAY).date())
    play(monkeypatch, scenario)


@db_only
def test_a_skipped_and_a_removed_dose_stay_so(monkeypatch):
    async def scenario(here):
        med_id = await here.save()
        made = await here.doses(med_id)
        await here.execute("UPDATE intake SET intake_stats = 'skipped' WHERE med_id = $1 AND intake_time_stamp = $2",
                           med_id, made[20])
        await here.execute("DELETE FROM intake WHERE med_id = $1 AND intake_time_stamp = $2", med_id, made[30])
        now = await here.days(SAVED, 12)
        assert await here.doses(med_id) == [d for d in plan(SAVED, (now + 29 * DAY).date()) if d != made[30]]
        assert await here.doses(med_id, "skipped") == [made[20]]
    play(monkeypatch, scenario)


@db_only
def test_the_demo_medicine_is_left_to_its_button(monkeypatch):
    """Its doses come from the button and are deleted by it, also when somebody gave it times on the medicine page."""
    async def scenario(here):
        meta = {"demo": api_reachy.DEMO_MEDICINE}
        plain = await here.save(dict(api_reachy.DEMO_SCHEDULE), prescription_meta=meta)
        timed = await here.save(prescription_meta=meta)
        await here.execute("DELETE FROM intake WHERE med_id = $1", timed)   # 「結束示範吃藥」
        await here.days(SAVED, 3)
        assert await here.doses(plain) == await here.doses(timed) == [] and stage()["ok"]
    play(monkeypatch, scenario)


@db_only
def test_a_closed_account_and_a_withdrawn_consent_get_no_new_doses(monkeypatch):
    async def scenario(here):
        await here.execute("INSERT INTO legal_document (kind, terms_version, language, sha256) "
                           "VALUES ('core', 'old', 'en', 'x') ON CONFLICT DO NOTHING")

        async def consent(granted):
            await here.execute(
                "INSERT INTO consent (u_id, kind, terms_version, language, document_sha256, scope, granted, source) "
                "VALUES ($1, 'core', 'old', 'en', 'x', 'core', $2, 'settings')", here.u_id, granted)

        med_id = await here.save()
        made = await here.doses(med_id)
        await here.execute('UPDATE "user" SET user_active = FALSE WHERE u_id = $1', here.u_id)
        await here.days(SAVED, 5)
        assert await here.doses(med_id) == made
        await here.execute('UPDATE "user" SET user_active = TRUE WHERE u_id = $1', here.u_id)
        await consent(True)
        await consent(False)
        now = await here.days(SAVED, 40)
        assert await here.doses(med_id) == made and stage()["ok"]
        await consent(True)   # an older version of the terms: the reminders go on while the new ones wait
        now = await here.days(now, 2)
        assert await here.doses(med_id) == made + plan(now - DAY, (now + 29 * DAY).date())
    play(monkeypatch, scenario)


# ── never twice, never in the past ──────────────────────────────────────────

@db_only
def test_two_runs_at_once_make_every_dose_once(monkeypatch):
    async def scenario(here):
        medicines = [await here.save() for _ in range(3)]
        now = SAVED + 20 * DAY
        await here.at(now)
        await asyncio.gather(*(dose_horizon_job.keep_doses_ahead() for _ in range(3)))
        for med_id in medicines:
            assert await here.doses(med_id) == plan(SAVED, (now + 29 * DAY).date())
    play(monkeypatch, scenario)


@db_only
def test_a_medicine_being_saved_is_not_seen_before_its_doses_are_there(monkeypatch):
    """Two writers each looking for a missing row, neither seeing the other's, would make it twice."""
    async def scenario(here):
        generate, seen = api_medications._generate_intake_schedule, []

        async def a_run_in_between(*args, start_at=None, **kwargs):
            if start_at is None and not seen:   # the save, not the job
                seen.append(None)
                await here.run(SAVED)
                seen.append(await here.pool.fetchval("SELECT COUNT(*) FROM intake WHERE u_id = $1", here.u_id))
            return await generate(*args, start_at=start_at, **kwargs)

        monkeypatch.setattr(api_medications, "_generate_intake_schedule", a_run_in_between)
        med_id = await here.save()
        assert seen == [None, 0]
        assert await here.doses(med_id) == plan(SAVED, datetime.date(2026, 12, 30))
    play(monkeypatch, scenario)


@db_only
def test_a_run_during_an_edit_waits_and_uses_what_was_saved(monkeypatch):
    async def scenario(here):
        med_id = await here.save()
        now = at_night(SAVED + 10 * DAY)
        async with here.a_run_waiting_for(med_id, now) as conn:   # as update_medication does it, half-way
            await conn.execute("UPDATE medication SET schedule_time = '{\"noon\": true}' WHERE med_id = $1", med_id)
            await conn.execute("DELETE FROM intake WHERE med_id = $1 AND intake_time_stamp > $2", med_id, now)
        assert await here.doses(med_id) == [d for d in plan(SAVED, now.date()) if d <= now] + plan(
            now, (now + 29 * DAY).date(), ("12:00",))
    play(monkeypatch, scenario)


@db_only
def test_after_40_days_off_the_doses_go_on_from_now(monkeypatch):
    async def scenario(here):
        med_id = await here.save()
        await here.days(SAVED, 2)
        made = await here.doses(med_id)
        back = SAVED + 42 * DAY   # 10:00: today's 08:00 has passed and is not made up
        await here.run(back)
        assert await here.doses(med_id) == made + plan(back, (back + 29 * DAY).date())
        assert min(d for d in await here.doses(med_id) if d not in made) > back
        assert stage()["ok"]
    play(monkeypatch, scenario)


@db_only
def test_40_days_asleep_while_a_run_waits_make_no_overdue_dose(monkeypatch):
    async def scenario(here):
        med_id = await here.save()
        made = await here.doses(med_id)
        back = SAVED + 45 * DAY
        async with here.a_run_waiting_for(med_id, at_night(SAVED + 5 * DAY)):
            await here.time_passes(back)
        assert await here.doses(med_id) == made + plan(back, (back + 29 * DAY).date())
        assert stage()["ok"]
    play(monkeypatch, scenario)


@db_only
def test_the_database_itself_refuses_a_dose_that_is_not_ahead(monkeypatch):
    """The time passes after the run read its clock: the doses already over are not made, the rest are."""
    async def scenario(here):
        med_id = await here.save()
        made, back = await here.doses(med_id), SAVED + 34 * DAY
        generate = api_medications._generate_intake_schedule

        async def asleep_before_the_insert(*args, **kwargs):
            await here.time_passes(back)
            return await generate(*args, **kwargs)

        monkeypatch.setattr(api_medications, "_generate_intake_schedule", asleep_before_the_insert)
        night = at_night(SAVED + 10 * DAY)
        await here.run(night)
        assert await here.doses(med_id) == made + plan(back, (night + 29 * DAY).date())
    play(monkeypatch, scenario)


@db_only
def test_a_consent_withdrawn_while_a_run_waits_gets_no_new_doses(monkeypatch):
    async def scenario(here):
        await here.execute("INSERT INTO legal_document (kind, terms_version, language, sha256) "
                           "VALUES ('core', 'old', 'en', 'x') ON CONFLICT DO NOTHING")
        med_id = await here.save()
        made = await here.doses(med_id)
        async with here.a_run_waiting_for(med_id, at_night(SAVED + 5 * DAY)):
            await here.execute(
                "INSERT INTO consent (u_id, kind, terms_version, language, document_sha256, scope, granted, source) "
                "VALUES ($1, 'core', 'old', 'en', 'x', 'core', FALSE, 'settings')", here.u_id)
        assert await here.doses(med_id) == made and stage()["ok"]
    play(monkeypatch, scenario)


@db_only
def test_the_clock_changes_in_another_country(monkeypatch):
    """Taiwan has no summer time; with a zone that has (New York, 14 March 2027: 02:00 to 03:00 does not exist, and
    7 November: 01:00 to 02:00 comes twice) each day still has its doses once, whatever night they were made on."""
    async def scenario(here):
        york = ZoneInfo("America/New_York")
        monkeypatch.setattr(dose_horizon_job, "_TZ", york)
        times = {"custom_times": ["01:30", "02:30"], "morning": True}
        for month, day in ((2, 1), (9, 25)):
            first = datetime.datetime(2027, month, day, 10, 0, tzinfo=york)
            await here.at(first)
            med_id = await here.save(times)
            now = await here.days(first, 60)
            whole = schedule.occurrences(times, first, horizon_days=90)
            assert (now + 29 * DAY).date() == whole[-1].date()
            doses = await here.doses(med_id)
            assert doses == [d.astimezone(TZ) for d in whole] and len(doses) == len(set(doses)) == 2 + 89 * 3 - 2
            await here.execute("DELETE FROM medication WHERE med_id = $1", med_id)
    play(monkeypatch, scenario)


# ── one bad medicine, and the safety net ────────────────────────────────────

@db_only
def test_one_bad_medicine_does_not_stop_the_others(monkeypatch, caplog):
    async def scenario(here):
        bad, good = await here.save(), await here.save()
        await here.execute("UPDATE medication SET use_before = '99999999999年1月1日' WHERE med_id = $1", bad)
        with caplog.at_level(logging.ERROR, logger="app"):
            now = await here.days(SAVED, 1)
        assert await here.doses(good) == plan(SAVED, (now + 29 * DAY).date())
        assert any(f"medicine {bad}" in r.message and "OverflowError" in r.message for r in caplog.records)
        assert not stage()["ok"] and "1 could not be extended" in stage()["detail"]
    play(monkeypatch, scenario)


@db_only
def test_a_running_medicine_without_a_dose_this_week_is_an_error_on_the_health_page(monkeypatch, caplog):
    async def scenario(here):
        silent, ended, unscheduled = await here.save(), await here.save(use_before="2026-12-04"), await here.save({})
        now = at_night(SAVED + 5 * DAY)
        await here.execute("DELETE FROM intake WHERE med_id = $1 AND intake_time_stamp BETWEEN $2 AND $3",
                           silent, now, now + 8 * DAY)
        with caplog.at_level(logging.ERROR, logger="app"):
            await here.run(now)
        assert any(f"medicine(s) {silent}:" in r.message for r in caplog.records if r.levelno == logging.ERROR)
        report = startup_report.summary()
        assert report["degraded"] == ["doses"]
        assert "1 medicine(s) with dose times have no dose in the next 7 days" in stage()["detail"]
        assert "Testamol" not in json.dumps(report) + caplog.text   # GET /health is public
        await here.execute("DELETE FROM intake WHERE med_id = $1", silent)   # gone altogether: made again
        await here.run(now)
        assert stage()["ok"]
    play(monkeypatch, scenario)


def test_a_run_that_fails_is_reported_and_never_raises(monkeypatch):
    def no_pool():
        raise RuntimeError("Database pool is not initialised")

    monkeypatch.setattr(dose_horizon_job, "get_pool", no_pool, raising=False)
    startup_report.begin()
    asyncio.run(dose_horizon_job.keep_doses_ahead())
    assert not stage()["ok"] and "RuntimeError" in stage()["detail"]
    startup_report._report.clear()


# ── when it runs, and who makes doses ───────────────────────────────────────

def test_the_doses_are_extended_every_night_and_right_after_a_start(monkeypatch):
    from app.jobs import scheduler as jobs

    added = {}

    class Scheduler:
        def add_job(self, function, trigger, id, **kwargs):
            added[id] = (function, trigger, kwargs)

        def start(self):
            pass

    monkeypatch.setattr(jobs, "scheduler", Scheduler())
    jobs.start_scheduler()
    function, trigger, kwargs = added["dose_horizon"]
    assert function is dose_horizon_job.keep_doses_ahead
    night = trigger.get_next_fire_time(None, SAVED)
    assert night == at_night(SAVED + DAY) and trigger.get_next_fire_time(night, night) == at_night(SAVED + 2 * DAY)
    assert abs(kwargs["next_run_time"] - datetime.datetime.now(TZ)) < datetime.timedelta(minutes=1)
    # the laptop may sleep at night: a run that comes late still runs, once
    assert kwargs["misfire_grace_time"] is None and kwargs["coalesce"] is True and kwargs["max_instances"] == 1


def _rows_made_and_rule_read(root: Path) -> tuple[list, list]:
    """(file, function) of every INSERT INTO intake and of every call of schedule.occurrences in app/."""
    inserts, calls = [], []
    for path in sorted(root.rglob("*.py")):
        name = path.relative_to(root).as_posix()
        tree = ast.parse(path.read_text(encoding="utf-8-sig"))
        for function in ast.walk(tree):
            if not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for node in ast.walk(function):
                if isinstance(node, ast.Constant) and isinstance(node.value, str) \
                        and "INSERT INTO intake " in " ".join(node.value.split()):
                    inserts.append((name, function.name))
                if isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "occurrences":
                    calls.append((name, function.name))
    return inserts, calls


def test_scheduled_doses_are_made_by_one_function(tmp_path):
    """Everything else that adds an intake row makes one dose for now: Take Now and the demo button."""
    app_dir = Path(api_medications.__file__).resolve().parent.parent
    inserts, calls = _rows_made_and_rule_read(app_dir)
    assert sorted(inserts) == [("routers/api_medications.py", "_generate_intake_schedule"),
                               ("routers/api_medications.py", "intake_now"),
                               ("routers/api_reachy.py", "_demo_dose")]
    assert sorted(calls) == [("jobs/dose_horizon_job.py", "_silent"),
                             ("routers/api_medications.py", "_generate_intake_schedule")]
    (tmp_path / "second.py").write_text(
        "async def f(conn):\n    schedule.occurrences({}, now)\n    await conn.execute('INSERT INTO intake (u_id)')\n",
        encoding="utf-8")
    assert _rows_made_and_rule_read(tmp_path) == ([("second.py", "f")], [("second.py", "f")])   # the guard sees one


_REMOVED = re.compile(r'(?:DELETE FROM|TRUNCATE)(?: TABLE)?(?: ONLY)? (?:public\.)?"?intake\b', re.I)
_MOVED = re.compile(r'UPDATE (?:public\.)?"?intake\b"?(?: \w+)? SET (?:(?! WHERE ).)*?\bintake_time_stamp *=', re.I)


def _doses_removed_or_moved(root: Path) -> list[str]:
    """The file of every statement that deletes rows of `intake` or gives them another time."""
    found = []
    for path in sorted(p for folder in ("app", "scripts", "sql") for p in (root / folder).rglob("*")
                       if p.suffix in (".py", ".sql", ".sh", ".ps1")):
        text = " ".join(path.read_text(encoding="utf-8-sig").split())
        found += [path.relative_to(root).as_posix()] * sum(len(rule.findall(text)) for rule in (_REMOVED, _MOVED))
    return found


def test_nobody_removes_or_moves_a_single_future_dose(tmp_path):
    """The job goes on from the medicine's last row. That is right only while a medicine's future doses are removed
    together, and made again when it goes on (_clear_future_doses), or belong to the demo medicine, which the job
    leaves alone. A third place here that takes away or moves a last dose would get it back the next night: read `after`
    in api_medications._generate_intake_schedule first."""
    root = Path(api_medications.__file__).resolve().parents[2]
    assert _doses_removed_or_moved(root) == ["app/routers/api_medications.py", "app/routers/api_reachy.py"]
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "third.py").write_text(
        'SQL = """DELETE FROM\n    "intake" WHERE intk_id = $1"""\n'
        'MOVE = "UPDATE intake SET reminder_sent = FALSE, intake_time_stamp = $2 WHERE intk_id = $1"\n'
        'NOT_A_MOVE = "UPDATE intake SET reminder_sent = TRUE WHERE intake_time_stamp = $1"\n', encoding="utf-8")
    assert _doses_removed_or_moved(tmp_path) == ["app/third.py"] * 2   # the guard sees one
