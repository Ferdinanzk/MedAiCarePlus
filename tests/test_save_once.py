"""What a person saves is added once, however often a page has to ask (app/services/save_once.py).

The web pages reach this laptop through a tunnel that loses answers, so they ask again; until 20 Dec 2026 a second request
added a second medicine, or the same refill twice (4 + 28 pills became 60). The database tests are opt-in
(RUN_DEMO_DB_TESTS=1 and DATABASE_URL of a throwaway database with sql/init.sql loaded; never the live one)."""

import asyncio
import json
import os
import re
import sys
import types
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from pydantic import ValidationError

_asyncpg_stub = types.ModuleType("asyncpg")
_asyncpg_stub.Pool = object
sys.modules.setdefault("asyncpg", _asyncpg_stub)

from app.jobs import conversation_retention_job
from app.routers import api_account, api_medications
from app.services import save_once

ROOT = Path(__file__).parents[1]
db_only = pytest.mark.skipif(os.getenv("RUN_DEMO_DB_TESTS") != "1", reason="isolated PostgreSQL check is opt-in")


# ── without a database ───────────────────────────────────────────────────────

def test_only_the_owner_knows_the_table():
    for path in (ROOT / "app").rglob("*.py"):
        if path.name not in ("save_once.py", "api_account.py"):   # the account's export names every table
            assert "saved_request" not in path.read_text(encoding="utf-8"), path


def test_every_call_that_adds_goes_through_the_owner():
    """A route that adds to what is stored would add twice when it is asked twice."""
    text = (ROOT / "app/routers/api_medications.py").read_text(encoding="utf-8")
    routes = re.split(r"(?=^@router\.)", text, flags=re.M)[1:]
    for path in ('post("")', 'post("/{med_id}/renew")', 'post("/{med_id}/supply")'):
        (route,) = [part for part in routes if part.startswith(f"@router.{path}")]
        assert "save_once.save_once(conn, u_id, payload.request_id," in route, path


def test_an_id_is_optional_and_a_uuid():
    assert api_medications.SupplyPayload(quantity=1).request_id is None
    assert api_medications.MedicationPayload(name="X").request_id is None
    for model, fields in ((api_medications.SupplyPayload, {"quantity": 1}), (api_medications.MedicationPayload, {"name": "X"})):
        with pytest.raises(ValidationError):
            model(**fields, request_id="twice")


def test_the_nightly_clean_up_forgets_old_ids_but_a_restore_does_not_ask_for_them(monkeypatch):
    queries = []

    class Conn:
        async def execute(self, query, *args):
            queries.append((query, args))

    class Pool:
        @asynccontextmanager
        async def acquire(self):
            yield Conn()

    # After a restore run_retention runs on the backup's own tables, and an older one has no saved_request.
    asyncio.run(conversation_retention_job.run_retention(Conn()))
    assert not any("saved_request" in query for query, _ in queries)
    monkeypatch.setattr(conversation_retention_job, "get_pool", Pool)
    asyncio.run(conversation_retention_job.purge_old_transcripts())
    assert [args for query, args in queries if "saved_request" in query] == [(400,)]


def test_the_export_holds_what_is_kept_about_a_person():
    assert "saved_request" in api_account.EXPORT_TABLES


# ── with one ─────────────────────────────────────────────────────────────────

class Home:
    """A throwaway database with one patient and one medicine with 4 pills left."""

    def __init__(self, pool, u_id, med_id):
        self.pool, self.u_id, self.med_id = pool, u_id, med_id

    async def person(self) -> int:
        return await self.pool.fetchval('INSERT INTO "user" (name, face_label) VALUES ($1, $2) RETURNING u_id', "Amy", str(uuid.uuid4()))

    async def add(self, request_id=None, name="Zincol", u_id=None):
        payload = api_medications.MedicationPayload(name=name, total_pills=30, schedule_time={"morning": True}, request_id=request_id)
        return said(await api_medications.create_medication(payload, {"u_id": u_id or self.u_id}))

    async def refill(self, request_id=None, quantity=28, med_id=None, u_id=None):
        payload = api_medications.SupplyPayload(quantity=quantity, request_id=request_id)
        return said(await api_medications.add_supply(med_id or self.med_id, payload, {"u_id": u_id or self.u_id}))

    async def renew(self, request_id=None, day="2026-12-20", med_id=None):
        payload = api_medications.MedicationPayload(name="Testamol", pills_remaining=28, request_id=request_id,
                                                    prescription_meta={"date_dispensed": day} if day else None)
        return said(await api_medications.renew(med_id or self.med_id, payload, False, {"u_id": self.u_id}))

    async def stored(self) -> dict:
        """What is there now: the medicine's pills, how many medicines, refill records and doses of the new ones."""
        return {
            "pills": float(await self.pool.fetchval("SELECT pills_remaining FROM medication WHERE med_id = $1", self.med_id)),
            "medicines": await self.pool.fetchval("SELECT count(*) FROM medication WHERE u_id = $1", self.u_id),
            "refills": await self.pool.fetchval("SELECT count(*) FROM medication_supply WHERE u_id = $1", self.u_id),
            "doubled doses": await self.pool.fetchval(
                "SELECT count(*) FROM (SELECT 1 FROM intake WHERE u_id = $1 GROUP BY med_id, intake_time_stamp HAVING count(*) > 1) d", self.u_id),
        }


def said(answer) -> tuple[int, dict]:
    """The status and the body, as a page gets them."""
    if hasattr(answer, "status_code"):
        return answer.status_code, json.loads(answer.body)
    return 200, json.loads(json.dumps(answer))


BEFORE = {"pills": 4.0, "medicines": 1, "refills": 0, "doubled doses": 0}
#: What each of the three calls adds, once.
ADDS = {
    "add": {**BEFORE, "medicines": 2},
    "refill": {**BEFORE, "pills": 32.0, "refills": 1},
    "renew": {**BEFORE, "pills": 32.0, "refills": 1},
}
each_call = pytest.mark.parametrize("call", list(ADDS))


@asynccontextmanager
async def home(monkeypatch):
    import asyncpg
    pool = await asyncpg.create_pool(os.environ["DATABASE_URL"], min_size=2, max_size=6)
    u_id = await pool.fetchval('INSERT INTO "user" (name, face_label) VALUES ($1, $2) RETURNING u_id', "Amy", str(uuid.uuid4()))
    med_id = await pool.fetchval(
        "INSERT INTO medication (u_id, med_name, pill_prescribed, pills_remaining, prescription_meta) "
        "VALUES ($1, 'Testamol', 30, 4, $2) RETURNING med_id", u_id, json.dumps({"date_dispensed": "2026-12-01"}))
    monkeypatch.setattr(api_medications, "get_pool", lambda: pool)
    try:
        yield Home(pool, u_id, med_id)
    finally:
        await pool.execute('DELETE FROM "user" WHERE u_id >= $1', u_id)
        await pool.close()


def play(monkeypatch, scenario) -> None:
    async def run():
        async with home(monkeypatch) as here:
            await asyncio.wait_for(scenario(here), 30)
    asyncio.run(run())


@db_only
@each_call
def test_the_same_id_again_gets_the_first_answer_and_writes_nothing(monkeypatch, call):
    async def scenario(here):
        request_id = uuid.uuid4()
        first = await getattr(here, call)(request_id)
        assert first[0] == 200 and await here.stored() == ADDS[call]
        for _ in range(2):
            assert await getattr(here, call)(request_id) == first
        assert await here.stored() == ADDS[call]
    play(monkeypatch, scenario)


@db_only
@each_call
def test_without_an_id_everything_is_as_before(monkeypatch, call):
    async def scenario(here):
        twice = [await getattr(here, call)(None, **({"day": None} if call == "renew" else {})) for _ in range(2)]
        assert [status for status, _ in twice] == [200, 200]
        assert await here.stored() == {**BEFORE, **({"medicines": 3} if call == "add" else {"pills": 60.0, "refills": 2})}
        assert await here.pool.fetchval("SELECT count(*) FROM saved_request WHERE u_id = $1", here.u_id) == 0
    play(monkeypatch, scenario)


@db_only
@each_call
def test_two_at_the_same_time_are_one(monkeypatch, call):
    """The page asked again while the first request still waited in the database."""
    async def scenario(here):
        request_id = uuid.uuid4()
        async with here.pool.acquire() as other:
            async with other.transaction():
                # The first has written its id and stands before its own write; the second stands before the id.
                await other.execute("LOCK TABLE intake, medication_supply IN ACCESS EXCLUSIVE MODE")
                first = asyncio.create_task(getattr(here, call)(request_id))
                await asyncio.sleep(0.5)
                second = asyncio.create_task(getattr(here, call)(request_id))
                await asyncio.sleep(0.5)
                assert not first.done() and not second.done()
        answers = await asyncio.gather(first, second)
        assert answers[0] == answers[1] and answers[0][0] == 200
        assert await here.stored() == ADDS[call]
    play(monkeypatch, scenario)


@db_only
def test_when_the_first_fails_the_one_that_waited_does_it(monkeypatch):
    async def scenario(here):
        request_id, let_go, done = uuid.uuid4(), asyncio.Event(), []

        async def ask(work):
            async with here.pool.acquire() as conn:
                async with conn.transaction():
                    return await save_once.save_once(conn, here.u_id, request_id, "refill", work(conn))

        def breaks(conn):
            async def work():
                await conn.execute("UPDATE medication SET pills_remaining = pills_remaining + 28 WHERE med_id = $1", here.med_id)
                await let_go.wait()
                raise ConnectionError("the server went down here")
            return work

        def works(conn):
            async def work():
                done.append(await conn.fetchval(
                    "UPDATE medication SET pills_remaining = pills_remaining + 28 WHERE med_id = $1 RETURNING pills_remaining", here.med_id))
                return {"pills": float(done[-1])}
            return work

        first = asyncio.create_task(ask(breaks))
        await asyncio.sleep(0.3)
        second = asyncio.create_task(ask(works))
        await asyncio.sleep(0.3)
        assert not second.done()
        let_go.set()
        with pytest.raises(ConnectionError):
            await first
        assert await second == {"pills": 32.0} == await ask(works)
        assert len(done) == 1 and await here.stored() == {**BEFORE, "pills": 32.0}
    play(monkeypatch, scenario)


@db_only
def test_a_refusal_keeps_no_id(monkeypatch):
    """Nothing was stored, so the same thing can be asked again once the reason is gone."""
    async def scenario(here):
        request_id = uuid.uuid4()
        await here.pool.execute("UPDATE medication SET is_active = FALSE WHERE med_id = $1", here.med_id)
        assert await here.renew(request_id) == (409, {"detail": "archived"})
        await here.pool.execute("UPDATE medication SET is_active = TRUE WHERE med_id = $1", here.med_id)
        assert (await here.renew(request_id))[0] == 200 and await here.stored() == ADDS["renew"]
        missing = uuid.uuid4()
        assert await here.refill(missing, med_id=here.med_id + 1000) == (404, {"detail": "Medication not found"})
        assert await here.pool.fetchval("SELECT count(*) FROM saved_request WHERE request_id = $1", missing) == 0
    play(monkeypatch, scenario)


@db_only
def test_another_persons_id_is_another_id(monkeypatch):
    async def scenario(here):
        request_id, other = uuid.uuid4(), await here.person()
        mine, theirs = await here.add(request_id), await here.add(request_id, name="Other", u_id=other)
        assert theirs[0] == 200 and theirs[1]["name"] == "Other" and theirs[1]["id"] != mine[1]["id"]
        # The medicine of somebody else stays theirs, with the id or without.
        assert (await here.refill(request_id, u_id=other))[0] == 409
        assert (await here.refill(uuid.uuid4(), u_id=other))[0] == 404
        assert await here.stored() == ADDS["add"]
    play(monkeypatch, scenario)


@db_only
def test_an_id_belongs_to_one_thing(monkeypatch):
    async def scenario(here):
        request_id = uuid.uuid4()
        assert (await here.refill(request_id))[0] == 200
        second = (await here.add(uuid.uuid4(), name="Second"))[1]["id"]
        used = (409, {"detail": "request_id_used"})
        assert await here.add(request_id) == used
        assert await here.renew(request_id) == used
        assert await here.refill(request_id, med_id=second) == used
        assert await here.stored() == {**ADDS["refill"], "medicines": 2}
    play(monkeypatch, scenario)


@db_only
def test_ids_go_after_400_days_and_with_the_account(monkeypatch):
    async def scenario(here):
        old, new = uuid.uuid4(), uuid.uuid4()
        await here.refill(old)
        await here.refill(new)
        age = "UPDATE saved_request SET created_at = NOW() - make_interval(days => $2) WHERE request_id = $1"
        await here.pool.execute(age, old, 401)
        await here.pool.execute(age, new, 399)
        monkeypatch.setattr(conversation_retention_job, "get_pool", lambda: here.pool)
        await conversation_retention_job.purge_old_transcripts()
        ids = "SELECT array_agg(request_id) FROM saved_request WHERE u_id = $1"
        assert await here.pool.fetchval(ids, here.u_id) == [new]
        before = await here.stored()
        assert (await here.refill(new))[0] == 200 and await here.stored() == before   # a page left open for a year
        await here.pool.execute('DELETE FROM "user" WHERE u_id = $1', here.u_id)
        assert await here.pool.fetchval(ids, here.u_id) is None
        await here.pool.execute('INSERT INTO "user" (u_id, name, face_label) VALUES ($1, $2, $3)', here.u_id, "Amy", str(uuid.uuid4()))
    play(monkeypatch, scenario)


@db_only
def test_a_refill_answers_what_it_added_also_when_it_is_asked_again_with_another_amount(monkeypatch):
    """The page announces the server's words: "28 added", not what stands in its field."""
    async def scenario(here):
        request_id = uuid.uuid4()
        status, answer = await here.refill(request_id, quantity=28)
        assert (status, answer["quantity"], answer["pills_remaining"]) == (200, 28, 32)
        assert await here.refill(request_id, quantity=50) == (200, answer)
        assert await here.stored() == ADDS["refill"]
    play(monkeypatch, scenario)


@db_only
def test_the_schema_can_run_again_over_stored_ids(monkeypatch):
    async def scenario(here):
        request_id = uuid.uuid4()
        first = await here.refill(request_id)
        await here.pool.execute((ROOT / "sql/init.sql").read_text(encoding="utf-8"))
        assert await here.refill(request_id) == first and await here.stored() == ADDS["refill"]
    play(monkeypatch, scenario)
