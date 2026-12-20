"""What the pages rely on when they ask for a dose to be changed, with two real connections at once.

1. A skip is for a dose that is still open. A page with an old list asks to skip a dose that the camera or 小慈 recorded in
   the meantime: until 20 Dec 2026 that turned "taken" into "skipped" and put the pill back, so the dose could be taken a
   second time.
2. A request without an answer may still be under way. The camera page sends the same one again (useDoseList.ts): the
   second one waits for the first, counts nothing twice, and its answer is the proof of what became of the dose.

The rows are kept and deleted at the end (opt-in: RUN_DEMO_DB_TESTS=1 and DATABASE_URL of a throwaway database with
sql/init.sql loaded; never the live one)."""

import asyncio
import json
import os
import uuid
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from app import database
from app.routers import api_intake, api_medications, api_monitor
from app.services import dose_emotion, intake_repository, monitor_service
from app.services.line_service import LineService

pytestmark = pytest.mark.skipif(os.getenv("RUN_DEMO_DB_TESTS") != "1", reason="isolated PostgreSQL check is opt-in")


class Home:
    """One patient with one open dose, 30 pills, and family who want to hear of a skipped dose."""

    def __init__(self, pool, u_id, med_id, dose, told):
        self.pool, self.u_id, self.med_id, self.dose, self.told = pool, u_id, med_id, dose, told

    @property
    def user(self):
        return {"u_id": self.u_id}

    async def camera(self):
        self.event = str(uuid.uuid4())
        state = SimpleNamespace(u_id=self.u_id, intk_id=self.dose, session_id=str(uuid.uuid4()), clip_enabled=False,
                                event_started_at=None)
        return await intake_repository.commit_monitored(
            state, {"event_id": self.event, "confidence": .9, "decision": "confirmed"}, "auto")

    async def by_hand(self, status="taken"):
        return await api_medications.update_intake_status(self.dose, {"status": status}, self.user)

    async def skip_on_the_page(self):
        return await self.by_hand("skipped")

    async def skip_and_tell_family(self):
        return await api_intake.skip_intake(api_intake.RecordPayload(intk_id=self.dose), self.user)

    async def manual(self):
        return await api_intake.record_intake(
            api_intake.RecordPayload(intk_id=self.dose, detection_method="manual"), self.user)

    def asked(self):
        """A camera session that saw a movement and asks whether the dose was taken."""
        self.session = api_monitor.registry.start(self.u_id, self.dose, "amy", "Amy")
        self.event = str(uuid.uuid4())
        self.session.candidate = {"event_id": self.event, "decision": "uncertain", "confidence": .6, "ready": True}

    async def yes(self):
        return await api_monitor.outcome(api_monitor.OutcomePayload(
            session_id=self.session.session_id, generation=self.session.generation, event_id=self.event,
            outcome="taken_confirmed"), self.user)

    async def stop(self):
        return await api_monitor.end(api_monitor.EndPayload(
            session_id=self.session.session_id, generation=self.session.generation), self.user)

    @asynccontextmanager
    async def busy(self):
        """The dose's row is locked, so what is asked now waits for it."""
        async with self.pool.acquire() as conn, conn.transaction():
            await conn.execute("SELECT 1 FROM intake WHERE intk_id = $1 FOR UPDATE", self.dose)
            yield

    async def line_up(self, *acts):
        """Starts them one after the other while the dose is busy; none may be answered before it is free."""
        running = []
        for act in acts:
            running.append(asyncio.create_task(act()))
            await asyncio.sleep(0.4)
        assert not any(task.done() for task in running)
        return running

    async def undo(self):
        return await intake_repository.undo_monitored(SimpleNamespace(u_id=self.u_id, session_id=None), self.event)

    async def status_and_stock(self):
        row = await self.pool.fetchrow("SELECT i.intake_stats, m.pills_remaining FROM intake i JOIN medication m "
                                       "USING (med_id) WHERE i.intk_id = $1", self.dose)
        return row["intake_stats"], int(row["pills_remaining"])

    async def everything(self):
        """All that a skip could change, and what family were told."""
        rows = [[dict(row) for row in await self.pool.fetch(f"SELECT * FROM {table} WHERE {column} = $1", self.u_id)]
                for table, column in (("intake", "u_id"), ("medication", "u_id"), ("monitor_event", "u_id"),
                                      ("notification_outbox", "u_id"))]
        return rows, list(self.told)


@asynccontextmanager
async def home(monkeypatch):
    import asyncpg
    pool = await asyncpg.create_pool(os.environ["DATABASE_URL"], min_size=2, max_size=8)
    monkeypatch.setattr(database, "_pool", pool)   # every get_pool() reads it
    monkeypatch.setattr(api_monitor, "registry", monitor_service.MonitorRegistry())
    detector = SimpleNamespace(end_session=AsyncMock())
    monkeypatch.setattr(monitor_service.IntakeDetectionService, "get_instance", classmethod(lambda cls: detector))
    for name in ("note_resolution", "finalize_soon"):
        monkeypatch.setattr(dose_emotion, name, lambda *args: None)   # writes by itself, after the test
    told = []
    monkeypatch.setattr(LineService, "get_instance", classmethod(
        lambda cls: SimpleNamespace(send_text=lambda to, text, **_: told.append(to))))
    u_id = await pool.fetchval('INSERT INTO "user" (name, email, face_label) VALUES ($1, $2, $3) RETURNING u_id',
                               "Amy", f"{uuid.uuid4()}@example.com", str(uuid.uuid4()))
    try:
        await pool.execute("INSERT INTO family_contacts (u_id, name, relationship, line_id, verified, notify_skipped) "
                           "VALUES ($1, 'Ben', 'family', 'U-family', TRUE, TRUE)", u_id)
        med_id = await pool.fetchval(
            "INSERT INTO medication (u_id, med_name, schedule_time, pill_prescribed, pills_remaining, is_active) "
            "VALUES ($1, 'Acetal', '{}'::jsonb, 30, 30, TRUE) RETURNING med_id", u_id)
        dose = await pool.fetchval("INSERT INTO intake (u_id, med_id, intake_time_stamp, intake_stats) "
                                   "VALUES ($1, $2, NOW(), 'pending') RETURNING intk_id", u_id, med_id)
        yield Home(pool, u_id, med_id, dose, told)
    finally:
        await pool.execute('DELETE FROM "user" WHERE u_id = $1', u_id)   # its medicine and dose go with it
        await pool.close()


def play(monkeypatch, scenario):
    async def run():
        async with home(monkeypatch) as here:
            await asyncio.wait_for(scenario(here), 60)
    asyncio.run(run())


def refused(answer):
    return getattr(answer, "status_code", 200) == 409 and json.loads(answer.body) == {"detail": "already_taken"}


SKIPS = [Home.skip_on_the_page, Home.skip_and_tell_family]


@pytest.mark.parametrize("skip", SKIPS, ids=lambda skip: skip.__name__)
@pytest.mark.parametrize("take", [Home.camera, Home.by_hand], ids=["camera", "by_hand"])
def test_a_dose_that_was_taken_is_not_skipped(monkeypatch, take, skip):
    async def scenario(here):
        await take(here)
        before = await here.everything()
        assert await here.status_and_stock() == ("taken", 29)
        assert refused(await skip(here))
        assert await here.everything() == before and here.told == []
    play(monkeypatch, scenario)


@pytest.mark.parametrize("skip", SKIPS, ids=lambda skip: skip.__name__)
@pytest.mark.parametrize("first", ["camera", "skip"])
def test_the_camera_and_a_skip_at_the_same_time(monkeypatch, first, skip):
    """Both wait for the dose, in this order. The first one counts, and the stock says the same as the dose."""
    async def scenario(here):
        acts = [here.camera, lambda: skip(here)]
        if first == "skip":
            acts.reverse()
        async with here.busy():
            running = await here.line_up(*acts)
        answers = await asyncio.gather(*running, return_exceptions=True)
        if first == "camera":
            assert answers[0]["status"] == "taken" and refused(answers[1])
            assert await here.status_and_stock() == ("taken", 29) and here.told == []
        else:
            assert isinstance(answers[1], ValueError)   # the camera is told that the dose is not open any more
            assert await here.status_and_stock() == ("skipped", 30)
            assert here.told == (["U-family"] if skip is Home.skip_and_tell_family else [])
    play(monkeypatch, scenario)


@pytest.mark.parametrize("take, back", [(Home.camera, Home.undo), (Home.by_hand, lambda here: here.by_hand("pending"))],
                         ids=["camera", "by_hand"])
def test_taking_back_still_works_and_then_the_dose_can_be_skipped(monkeypatch, take, back):
    async def scenario(here):
        await take(here)
        assert refused(await here.skip_on_the_page())
        await back(here)
        assert await here.status_and_stock() == ("pending", 30)
        assert (await here.skip_on_the_page())["changed"] is True
        assert await here.status_and_stock() == ("skipped", 30)
    play(monkeypatch, scenario)


@pytest.mark.parametrize("status", ["pending", "missed"])
def test_an_open_or_missed_dose_is_skipped_once_and_family_hear_it_once(monkeypatch, status):
    async def scenario(here):
        await here.pool.execute("UPDATE intake SET intake_stats = $1 WHERE intk_id = $2", status, here.dose)
        for _ in range(2):
            assert (await here.skip_and_tell_family())["status"] == "skipped"
        assert (await here.skip_on_the_page())["changed"] is False
        assert await here.status_and_stock() == ("skipped", 30) and here.told == ["U-family"]
    play(monkeypatch, scenario)


# ── The same request again, because the first one had no answer ──

@pytest.mark.parametrize("before, ask, status, stock", [
    (None, Home.manual, "taken", 29), (None, Home.skip_on_the_page, "skipped", 30), (Home.camera, Home.undo, "pending", 30),
], ids=["manual", "skip", "undo"])
def test_the_same_request_again_waits_for_the_first_and_counts_once(monkeypatch, before, ask, status, stock):
    async def scenario(here):
        if before:
            await before(here)
        async with here.busy():
            running = await here.line_up(lambda: ask(here), lambda: ask(here))
        first, second = await asyncio.gather(*running)
        news = (lambda answer: not answer["already_corrected"]) if ask is Home.undo else (lambda answer: answer["changed"])
        assert (news(first), news(second)) == (True, False)
        assert await here.status_and_stock() == (status, stock)
        assert await here.pool.fetchval("SELECT COUNT(*) FROM monitor_event WHERE u_id = $1 AND outcome = 'taken'",
                                        here.u_id) == 0
    play(monkeypatch, scenario)


def no_more(answer):
    return isinstance(answer, HTTPException) and answer.status_code == 409


def test_the_same_yes_again_waits_for_the_first_and_counts_once(monkeypatch):
    async def scenario(here):
        here.asked()
        async with here.busy():
            running = await here.line_up(here.yes, here.yes)
        first, second = await asyncio.gather(*running, return_exceptions=True)
        assert first["recorded"]["status"] == "taken" and no_more(second)
        assert await here.status_and_stock() == ("taken", 29)
    play(monkeypatch, scenario)


def test_stop_answers_only_when_the_yes_before_it_is_over_and_then_a_second_one_is_refused(monkeypatch):
    async def scenario(here):
        here.asked()
        async with here.busy():
            running = await here.line_up(here.yes, here.stop)
            assert not here.session.ended
        first, _ = await asyncio.gather(*running)
        assert first["recorded"]["status"] == "taken"
        for again in (here.yes, here.stop):
            with pytest.raises(HTTPException) as refused_now:
                await again()
            assert refused_now.value.status_code == 409
        assert await here.status_and_stock() == ("taken", 29)
    play(monkeypatch, scenario)


def test_a_yes_that_waits_behind_stop_records_nothing(monkeypatch):
    """It came to the server after "stop", and the page has read "still open" since: it would be offered again."""
    async def scenario(here):
        here.asked()
        async with here.session.lock:   # a picture is being looked at
            running = await here.line_up(here.stop, here.yes)
        _, late = await asyncio.gather(*running, return_exceptions=True)
        assert no_more(late)
        assert await here.status_and_stock() == ("pending", 30)
    play(monkeypatch, scenario)


@pytest.mark.parametrize("first", ["manual", "skip"])
def test_two_pages_ask_for_the_same_dose_and_each_asks_again(monkeypatch, first):
    """One page records it, the other one skips it, and each sends its request twice: taken once, and never undone."""
    async def scenario(here):
        acts = [here.manual, here.skip_on_the_page]
        if first == "skip":
            acts.reverse()
        async with here.busy():
            running = await here.line_up(*acts)
        await asyncio.gather(*running)
        assert await here.status_and_stock() == ("taken", 29)   # "I have taken it" also counts after a skip
        assert (await here.manual())["changed"] is False and refused(await here.skip_on_the_page())
        assert await here.status_and_stock() == ("taken", 29)
    play(monkeypatch, scenario)
