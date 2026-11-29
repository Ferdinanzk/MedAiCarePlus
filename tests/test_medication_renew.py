"""Task 3 of the LINE photo renewal (.superpowers/sdd/2026-11-29-line-photo-renewal-and-blocks): a new bag for a
medicine the patient already has renews it (pills added, last day moved, the paper's facts replaced) instead of
making a second one, under the medicine's row lock, with every refusal before the first write."""

import asyncio
import copy
import datetime
import json
import re
import sys
import types
from decimal import Decimal

import pytest

_asyncpg_stub = types.ModuleType("asyncpg")
_asyncpg_stub.Pool = object
sys.modules.setdefault("asyncpg", _asyncpg_stub)

from app.routers import api_medications  # noqa: E402

TZ = api_medications._MEDCARE_TZ
NOW = datetime.datetime(2026, 10, 5, 12, 0, tzinfo=TZ)   # the fake database's clock and the dose generator's
MORNING = {"morning": True}


# ── fakes ────────────────────────────────────────────────────────────────────

def _med(**overrides):
    """A stored medicine as asyncpg gives it: the two JSONB columns as JSON text (no codec is registered)."""
    row = {"med_id": 5, "u_id": 7, "med_name": "Testamol", "dosage": "500mg", "pill_prescribed": 6,
           "pills_remaining": Decimal("6.00"), "use_before": "2026-10-07", "is_active": True,
           "schedule_time": json.dumps(MORNING),
           "prescription_meta": json.dumps({"date_dispensed": "2026-09-26", "days": 6, "as_needed": False}),
           "dose_form": "solid_oral", "units_per_dose": Decimal("1.00"), "min_interval_minutes": None,
           "max_daily_doses": None, "instructions": "飯後", "warning": None, "pill_description": "白色圓形"}
    row.update(overrides)
    return row


def _dose(day: int, status: str = "pending", hour: int = 8) -> dict:
    return {"u_id": 7, "med_id": 5, "at": datetime.datetime(2026, 10, day, hour, 0, tzinfo=TZ), "status": status}


class FakeDB:
    def __init__(self, med=None):
        self.meds = {5: med or _med()}
        # The old course's doses: one taken this morning, two still to come.
        self.intakes = [_dose(5, "taken"), _dose(6), _dose(7)]
        self.supply = []
        self.writes = []       # every write, in order
        self.locked = []       # the row-lock reads

    def state(self):
        return copy.deepcopy((self.meds, self.intakes, self.supply))

    def restore(self, state):
        self.meds, self.intakes, self.supply = state


class FakeConn:
    def __init__(self, db):
        self.db = db
        self.in_transaction = False

    def transaction(self):
        conn = self

        class Transaction:
            async def __aenter__(self):
                conn.in_transaction = True
                conn.writes_before = len(conn.db.writes)
                self.saved = conn.db.state()

            async def __aexit__(self, exc_type, exc, tb):
                if exc_type is not None:
                    conn.db.restore(self.saved)
                conn.in_transaction = False
                return False

        return Transaction()

    async def fetchrow(self, query, *args):
        assert "FROM medication" in query and "med_id=$1 AND u_id=$2" in query, query
        assert query.rstrip().endswith("FOR UPDATE") and self.in_transaction, query
        assert len(self.db.writes) == self.writes_before, "the row lock comes before any write"
        self.db.locked.append(args)
        med = self.db.meds.get(args[0])
        return dict(med) if med and med["u_id"] == args[1] else None

    async def fetchval(self, query, *args):
        """insert_medication's INSERT (POST /api/medications), in its argument order; the new medicine is 5."""
        assert "INSERT INTO medication" in query and "RETURNING med_id" in query
        self.db.writes.append((query, args))
        columns = ("u_id", "med_name", "dosage", "pill_prescribed", "pills_remaining", "instructions", "warning",
                   "pill_description", "use_before", "is_active", "schedule_time", "prescription_meta", "dose_form",
                   "units_per_dose", "min_interval_minutes", "max_daily_doses")
        self.db.meds[5] = {"med_id": 5, **dict(zip(columns, args))}
        return 5

    async def execute(self, query, *args):
        assert self.in_transaction
        self.db.writes.append((query, args))
        if query.lstrip().startswith("UPDATE medication"):
            med_id, u_id = args[0], args[1]
            assert "WHERE med_id=$1 AND u_id=$2" in query
            sets = re.search(r"SET (.*?) WHERE", query, re.S).group(1)
            med = self.db.meds[med_id]
            assert med["u_id"] == u_id
            for part in sets.split(","):
                column, place = (piece.strip() for piece in part.split("="))
                med[column] = args[int(place.lstrip("$")) - 1]
            return
        if "INSERT INTO medication_supply" in query:
            u_id, med_id, quantity, note = args
            self.db.supply.append({"u_id": u_id, "med_id": med_id, "quantity": quantity, "note": note})
            return
        if "DELETE FROM intake" in query:
            assert "intake_stats IN ('pending', 'missed')" in query and "intake_time_stamp > NOW()" in query
            self.db.intakes = [d for d in self.db.intakes if not (
                d["med_id"] == args[0] and d["u_id"] == args[1] and d["status"] in ("pending", "missed")
                and d["at"] > NOW)]
            return
        raise AssertionError(query)

    async def executemany(self, query, rows):
        """Like the real table: no unique constraint on (u_id, med_id, time), so only the statement's own
        NOT EXISTS keeps a time from getting a second row."""
        assert "INSERT INTO intake" in query and self.in_transaction
        self.db.writes.append((query, rows))
        guarded = ("WHERE NOT EXISTS (SELECT 1 FROM intake WHERE u_id = $1 AND med_id = $2 "
                   "AND intake_time_stamp = $3)") in query
        for u_id, med_id, at in rows:
            if guarded and any((d["u_id"], d["med_id"], d["at"]) == (u_id, med_id, at) for d in self.db.intakes):
                continue
            self.db.intakes.append({"u_id": u_id, "med_id": med_id, "at": at, "status": "pending"})


class FakePool:
    def __init__(self, db):
        self.db = db

    def acquire(self):
        conn = FakeConn(self.db)

        class Acquire:
            async def __aenter__(self):
                return conn

            async def __aexit__(self, *exc):
                return False

        return Acquire()


@pytest.fixture(autouse=True)
def fixed_clock(monkeypatch):
    """The dose generator runs at NOW, the fake database's clock for NOW()."""
    generate = api_medications._generate_intake_schedule

    async def at_now(conn, med_id, u_id, schedule_time, use_before, start_at=None):
        await generate(conn, med_id, u_id, schedule_time, use_before, start_at=NOW)

    monkeypatch.setattr(api_medications, "_generate_intake_schedule", at_now)


def _payload(**overrides):
    """What renewal_payload gives for a new bag: the pills to add, the new last day, the new paper's facts."""
    data = {"name": "Testamol", "dosage": "500mg", "total_pills": 15, "pills_remaining": Decimal("15"),
            "use_before": "2026-10-12", "schedule_time": dict(MORNING), "units_per_dose": Decimal("1"),
            "prescription_meta": {"date_dispensed": "2026-10-03", "days": 5, "course_end": "2026-10-12"}}
    data.update(overrides)
    return api_medications.MedicationPayload(**data)


def _renew(db, payload, *, u_id=7, med_id=5, apply_way=False):
    async def run():
        conn = FakeConn(db)
        async with conn.transaction():
            return await api_medications.renew_medication(conn, u_id, med_id, payload, apply_way=apply_way)
    return asyncio.run(run())


def _meta(db):
    return json.loads(db.meds[5]["prescription_meta"])


def _future_days(db):
    return [d["at"].date().day for d in db.intakes if d["status"] == "pending"]


def _pending_after_now(db):
    return sorted((d["at"].day, d["at"].hour) for d in db.intakes if d["status"] == "pending" and d["at"] > NOW)


# ── a renewal ────────────────────────────────────────────────────────────────

def test_renewal_adds_pills_and_moves_the_last_day():
    db = FakeDB()
    result = _renew(db, _payload())
    assert result == {"id": 5, "pills_remaining": 21.0, "use_before": "2026-10-12"}
    med = db.meds[5]
    assert med["pills_remaining"] == Decimal("21") and med["use_before"] == "2026-10-12"
    assert _meta(db)["date_dispensed"] == "2026-10-03" and _meta(db)["days"] == 5
    assert db.supply == [{"u_id": 7, "med_id": 5, "quantity": Decimal("15"), "note": "續藥 2026-10-03，5 天"}]
    # The future doses are cleared and made again up to the new last day; this morning's taken dose stays.
    assert [d["status"] for d in db.intakes if d["at"].day == 5] == ["taken"]
    assert _future_days(db) == [6, 7, 8, 9, 10, 11, 12]
    assert any("DELETE FROM intake" in query for query, _ in db.writes)
    assert db.locked == [(5, 7)]
    assert (med["med_name"], med["is_active"], med["pill_prescribed"]) == ("Testamol", True, 6)


def test_no_last_day_in_the_payload_keeps_the_medicines():
    db = FakeDB()
    before = copy.deepcopy(db.intakes)
    result = _renew(db, _payload(use_before=None))
    assert result["use_before"] == "2026-10-07" and db.meds[5]["use_before"] == "2026-10-07"
    assert db.meds[5]["pills_remaining"] == Decimal("21")
    assert db.intakes == before   # same schedule, same last day: the doses are untouched
    assert [q for q, _ in db.writes if "INSERT INTO intake" in q or "DELETE FROM intake" in q] == []


def test_the_same_bag_is_refused():
    db = FakeDB(_med(prescription_meta=json.dumps({"date_dispensed": "2026-10-03", "days": 5})))
    before = db.state()
    with pytest.raises(api_medications.RenewError) as refused:
        _renew(db, _payload())
    assert refused.value.code == "same_bag"
    assert db.writes == [] and db.state() == before


def test_an_older_bag_is_refused_too():
    db = FakeDB(_med(prescription_meta=json.dumps({"date_dispensed": "2026-10-03"})))
    with pytest.raises(api_medications.RenewError) as refused:
        _renew(db, _payload(prescription_meta={"date_dispensed": "2026-09-30"}))
    assert refused.value.code == "same_bag" and db.writes == []


def test_a_second_renewal_of_one_bag_is_refused():
    db = FakeDB()
    _renew(db, _payload())
    writes = len(db.writes)
    with pytest.raises(api_medications.RenewError) as refused:
        _renew(db, _payload())
    assert refused.value.code == "same_bag"
    assert db.meds[5]["pills_remaining"] == Decimal("21") and len(db.supply) == 1 and len(db.writes) == writes


def test_an_archived_medicine_is_refused():
    db = FakeDB(_med(is_active=False))
    with pytest.raises(api_medications.RenewError) as refused:
        _renew(db, _payload())
    assert refused.value.code == "archived" and db.writes == []


def test_another_users_medicine_is_not_found():
    db = FakeDB()
    with pytest.raises(api_medications.RenewError) as refused:
        _renew(db, _payload(), u_id=8)
    assert refused.value.code == "not_found" and db.writes == []
    with pytest.raises(api_medications.RenewError) as missing:
        _renew(db, _payload(), med_id=99)
    assert missing.value.code == "not_found" and db.writes == []


def test_half_tablets_and_overflow():
    db = FakeDB()
    assert _renew(db, _payload(pills_remaining=Decimal("0.5")))["pills_remaining"] == 6.5
    assert db.meds[5]["pills_remaining"] == Decimal("6.5") and db.supply[0]["quantity"] == Decimal("0.5")

    db = FakeDB(_med(pills_remaining=Decimal("999990.00")))
    with pytest.raises(api_medications.RenewError) as refused:
        _renew(db, _payload(pills_remaining=Decimal("10")))   # a sum of 1,000,000
    assert refused.value.code == "no_pills" and db.writes == []

    db = FakeDB(_med(pills_remaining=Decimal("999990.00")))
    assert _renew(db, _payload(pills_remaining=Decimal("9.99")))["pills_remaining"] == 999999.99


def test_the_pills_come_from_total_pills_when_pills_remaining_is_missing():
    db = FakeDB()
    assert _renew(db, _payload(pills_remaining=None, total_pills=10))["pills_remaining"] == 16.0
    db = FakeDB()
    with pytest.raises(api_medications.RenewError) as refused:
        _renew(db, _payload(pills_remaining=None, total_pills=0))
    assert refused.value.code == "no_pills" and db.writes == []


def test_a_hand_added_medicine_can_be_renewed():
    db = FakeDB(_med(prescription_meta=None))
    _renew(db, _payload())
    assert _meta(db) == {"date_dispensed": "2026-10-03", "days": 5, "course_end": "2026-10-12"}
    assert db.meds[5]["pills_remaining"] == Decimal("21")


def test_a_payload_without_paper_facts_keeps_the_stored_ones():
    db = FakeDB()
    _renew(db, _payload(prescription_meta=None))
    assert _meta(db) == {"date_dispensed": "2026-09-26", "days": 6, "as_needed": False}
    assert db.supply[0]["note"] == "續藥"


# ── the way of taking ────────────────────────────────────────────────────────

WAY = ("dosage", "dose_form", "units_per_dose", "schedule_time", "min_interval_minutes", "max_daily_doses",
       "instructions", "warning", "pill_description")


def _other_way(**overrides):
    return _payload(dosage="1000mg", dose_form="liquid", units_per_dose=Decimal("2"),
                    schedule_time={"morning": True, "night": True}, min_interval_minutes=600, max_daily_doses=2,
                    instructions="睡前", warning="嗜睡", pill_description="黃色",
                    prescription_meta={"date_dispensed": "2026-10-03", "days": 5, "as_needed": True}, **overrides)


def test_a_plain_renewal_leaves_the_way_of_taking():
    db = FakeDB()
    before = {column: db.meds[5][column] for column in WAY}
    doses = copy.deepcopy(db.intakes)
    _renew(db, _other_way(use_before=None))
    assert {column: db.meds[5][column] for column in WAY} == before
    assert _meta(db)["as_needed"] is False and _meta(db)["date_dispensed"] == "2026-10-03"
    assert db.intakes == doses   # the payload's other schedule remakes no dose
    update = next(query for query, _ in db.writes if query.lstrip().startswith("UPDATE medication"))
    assert not any(f"{column}=" in update for column in WAY)   # not written at all
    assert db.meds[5]["pills_remaining"] == Decimal("21")


def test_a_plain_renewal_does_not_add_an_as_needed_the_medicine_never_had():
    db = FakeDB(_med(prescription_meta=json.dumps({"date_dispensed": "2026-09-26"})))
    _renew(db, _other_way(use_before=None))
    assert "as_needed" not in _meta(db)


def test_apply_way_replaces_it_and_keeps_the_weekdays():
    db = FakeDB(_med(schedule_time=json.dumps({"morning": True, "weekdays": [7]})))
    _renew(db, _other_way(use_before="2026-10-12"), apply_way=True)
    med = db.meds[5]
    assert json.loads(med["schedule_time"]) == {"morning": True, "night": True, "weekdays": [7]}
    assert (med["dosage"], med["dose_form"], med["units_per_dose"]) == ("1000mg", "liquid", Decimal("2"))
    assert (med["min_interval_minutes"], med["max_daily_doses"]) == (600, 2)
    assert (med["instructions"], med["warning"], med["pill_description"]) == ("睡前", "嗜睡", "黃色")
    assert _meta(db)["as_needed"] is True
    # Remade on Sundays only, morning and night, up to the new last day (Sunday 11 October).
    assert sorted(d["at"] for d in db.intakes if d["status"] == "pending") == [
        datetime.datetime(2026, 10, 11, 8, 0, tzinfo=TZ), datetime.datetime(2026, 10, 11, 20, 0, tzinfo=TZ)]
    assert (med["med_name"], med["is_active"], med["pill_prescribed"]) == ("Testamol", True, 6)


def test_apply_way_keeps_what_the_payload_leaves_out():
    db = FakeDB(_med(min_interval_minutes=480, max_daily_doses=3, warning="勿與酒併用"))
    _renew(db, _payload(dose_form=None, units_per_dose=None, instructions=None, warning=None,
                        pill_description=None), apply_way=True)
    med = db.meds[5]
    assert (med["dose_form"], med["units_per_dose"]) == ("solid_oral", Decimal("1.00"))
    assert (med["min_interval_minutes"], med["max_daily_doses"]) == (480, 3)
    assert (med["instructions"], med["warning"], med["pill_description"]) == ("飯後", "勿與酒併用", "白色圓形")


def test_stored_json_text_is_decoded():
    db = FakeDB(_med(schedule_time=json.dumps({"morning": True, "weekdays": [1, 3]}),
                     prescription_meta=json.dumps({"date_dispensed": "2026-09-26", "as_needed": True})))
    assert isinstance(db.meds[5]["schedule_time"], str) and isinstance(db.meds[5]["prescription_meta"], str)
    doses = copy.deepcopy(db.intakes)
    _renew(db, _payload(use_before=None, schedule_time={"morning": True}), apply_way=True)
    assert json.loads(db.meds[5]["schedule_time"]) == {"morning": True, "weekdays": [1, 3]}
    assert db.intakes == doses   # the decoded stored schedule has the same signature: nothing remade
    # A plain renewal keeps the as_needed it read from the stored text.
    db = FakeDB(_med(prescription_meta=json.dumps({"date_dispensed": "2026-09-26", "as_needed": True})))
    _renew(db, _payload(prescription_meta={"date_dispensed": "2026-10-03", "as_needed": False}))
    assert _meta(db)["as_needed"] is True
    # The same bag is found in the stored text.
    db = FakeDB(_med(prescription_meta=json.dumps({"date_dispensed": "2026-10-03"})))
    with pytest.raises(api_medications.RenewError) as refused:
        _renew(db, _payload())
    assert refused.value.code == "same_bag" and db.writes == []


def test_a_plain_renewal_remakes_the_doses_from_the_stored_schedule():
    db = FakeDB()
    _renew(db, _other_way(use_before="2026-10-12"))   # the payload says morning and night
    assert _pending_after_now(db) == [(day, 8) for day in range(6, 13)]   # the medicine's: morning only
    assert json.loads(db.meds[5]["schedule_time"]) == MORNING


def test_apply_way_stores_the_payloads_own_weekdays():
    db = FakeDB(_med(schedule_time=json.dumps({"morning": True, "weekdays": [7]})))
    _renew(db, _payload(schedule_time={"morning": True, "weekdays": [1]}), apply_way=True)
    assert json.loads(db.meds[5]["schedule_time"]) == {"morning": True, "weekdays": [1]}
    assert _pending_after_now(db) == [(12, 8)]   # Monday 12 October, the new last day


# ── A: no second dose row for a time that already has one ───────────────────

def test_a_renewal_never_doubles_a_dose_already_handled():
    times = {"custom_times": ["16:00", "18:00"], "night": True, "bedtime": True}
    db = FakeDB(_med(schedule_time=json.dumps(times)))
    # Today's future doses: taken early, skipped ahead, waiting for family, and one still to take.
    db.intakes = [_dose(5, "taken", 16), _dose(5, "skipped", 18), _dose(5, "pending_confirmation", 20),
                  _dose(5, "pending", 22)]
    _renew(db, _payload(schedule_time=times))   # moves the last day: the future doses are cleared and remade

    def today_at(hour):
        return [d["status"] for d in db.intakes if d["at"] == datetime.datetime(2026, 10, 5, hour, 0, tzinfo=TZ)]

    assert (today_at(16), today_at(18), today_at(20), today_at(22)) == (
        ["taken"], ["skipped"], ["pending_confirmation"], ["pending"])
    assert len([d for d in db.intakes if d["at"].day == 6]) == 4   # tomorrow's new course: one row per time


def test_the_dose_generator_inserts_only_times_without_a_row():
    query = []

    class Conn:
        async def executemany(self, sql, rows):
            query.append(sql)

    asyncio.run(api_medications._generate_intake_schedule(Conn(), 5, 7, MORNING, "2026-10-07", start_at=NOW))
    assert "WHERE NOT EXISTS (SELECT 1 FROM intake WHERE u_id = $1 AND med_id = $2 AND intake_time_stamp = $3)" \
        in query[0]


# ── B: under apply_way an empty value never erases a stored one ─────────────

def test_apply_way_keeps_the_strength_when_the_payload_has_none():
    for dosage in (None, "  "):
        db = FakeDB()
        _renew(db, _payload(dosage=dosage), apply_way=True)
        assert db.meds[5]["dosage"] == "500mg"


# ── S1 (final fix wave): a way of taking that changes takes the card's limits ─

def _limits(db):
    return db.meds[5]["min_interval_minutes"], db.meds[5]["max_daily_doses"]


def test_apply_way_with_other_dose_times_and_no_limits_resets_both_to_the_default():
    # At most 3 a day, 6 hours apart, confirmed as four times a day: the stored limits would refuse a dose daily.
    db = FakeDB(_med(min_interval_minutes=360, max_daily_doses=3))
    _renew(db, _payload(schedule_time={"morning": True, "noon": True, "night": True, "bedtime": True},
                        min_interval_minutes=None, max_daily_doses=None), apply_way=True)
    assert _limits(db) == (None, None)   # NULL: the defaults worked out from the new times


@pytest.mark.parametrize("stored_as_needed, paper_as_needed", [(False, True), (True, None)])
def test_apply_way_with_another_as_needed_mark_and_no_limits_resets_both(stored_as_needed, paper_as_needed):
    db = FakeDB(_med(min_interval_minutes=240, max_daily_doses=3, prescription_meta=json.dumps(
        {"date_dispensed": "2026-09-26", "as_needed": stored_as_needed})))
    meta = {"date_dispensed": "2026-10-03", "days": 5}
    if paper_as_needed is not None:
        meta["as_needed"] = paper_as_needed
    _renew(db, _payload(prescription_meta=meta, min_interval_minutes=None, max_daily_doses=None), apply_way=True)
    assert json.loads(db.meds[5]["schedule_time"]) == MORNING   # the same dose times
    assert _limits(db) == (None, None)


def test_apply_way_with_the_same_times_and_mark_keeps_the_stored_limits():
    db = FakeDB(_med(min_interval_minutes=240, max_daily_doses=3))
    _renew(db, _payload(min_interval_minutes=None, max_daily_doses=None,
                        prescription_meta={"date_dispensed": "2026-10-03", "days": 5, "as_needed": False}),
           apply_way=True)
    assert _limits(db) == (240, 3)
    db = FakeDB(_med(min_interval_minutes=240, max_daily_doses=3))
    _renew(db, _payload(schedule_time=None, min_interval_minutes=None, max_daily_doses=None), apply_way=True)
    assert _limits(db) == (240, 3)   # no dose time on the card: the stored times stay, and so do the limits


@pytest.mark.parametrize("schedule_time, as_needed", [
    ({"morning": True, "night": True}, False), (MORNING, True), (MORNING, False)])
def test_apply_way_writes_the_cards_own_limits_in_every_case(schedule_time, as_needed):
    db = FakeDB(_med(min_interval_minutes=240, max_daily_doses=3))
    _renew(db, _payload(schedule_time=schedule_time, min_interval_minutes=600, max_daily_doses=2,
                        prescription_meta={"date_dispensed": "2026-10-03", "days": 5, "as_needed": as_needed}),
           apply_way=True)
    assert _limits(db) == (600, 2)


def test_a_plain_renewal_never_writes_the_limits_even_with_other_times():
    db = FakeDB(_med(min_interval_minutes=240, max_daily_doses=3))
    _renew(db, _payload(schedule_time={"morning": True, "night": True}, min_interval_minutes=None,
                        max_daily_doses=None))
    assert _limits(db) == (240, 3)


# ── S2 (final fix wave): a card's token refuses the same card twice ─────────

def _create(db, payload, u_id=7):
    async def run():
        conn = FakeConn(db)
        async with conn.transaction():
            return await api_medications.insert_medication(conn, u_id, payload)
    return asyncio.run(run())


def _undated(token=None, **overrides):
    """A card of a paper with no dispensing date, with its token when given."""
    meta = {"days": 5}
    if token is not None:
        meta["scan_token"] = token
    return _payload(prescription_meta=meta, **overrides)


def test_a_created_medicine_keeps_its_cards_token():
    db = FakeDB()
    db.meds = {}
    assert _create(db, _undated("card-1", use_before="2026-10-12"))["id"] == 5
    assert _meta(db) == {"days": 5, "scan_token": "card-1"}


def test_a_renewal_with_the_token_the_medicine_was_created_with_is_the_same_bag():
    db = FakeDB()
    db.meds = {}
    _create(db, _undated("card-1"))
    before = db.state()
    writes = len(db.writes)
    for apply_way in (False, True):
        with pytest.raises(api_medications.RenewError) as refused:
            _renew(db, _undated("card-1"), apply_way=apply_way)
        assert refused.value.code == "same_bag"
        assert len(db.writes) == writes and db.state() == before   # nothing written


@pytest.mark.parametrize("apply_way", [False, True])
def test_a_renewal_with_another_token_renews_and_stores_it_and_is_refused_a_second_time(apply_way):
    db = FakeDB(_med(prescription_meta=json.dumps({"days": 6, "scan_token": "card-1"})))   # no dispensing date
    _renew(db, _undated("card-2"), apply_way=apply_way)
    assert db.meds[5]["pills_remaining"] == Decimal("21") and _meta(db)["scan_token"] == "card-2"
    before, writes = db.state(), len(db.writes)
    with pytest.raises(api_medications.RenewError) as refused:   # the same card posted again: a lost answer
        _renew(db, _undated("card-2"), apply_way=apply_way)
    assert refused.value.code == "same_bag"
    assert len(db.writes) == writes and db.state() == before
    assert db.meds[5]["pills_remaining"] == Decimal("21") and len(db.supply) == 1


def test_a_renewal_without_a_token_renews_and_keeps_the_stored_one():
    db = FakeDB(_med(prescription_meta=json.dumps({"days": 6, "scan_token": "card-1"})))
    _renew(db, _undated())                      # LINE sends no token
    assert db.meds[5]["pills_remaining"] == Decimal("21") and _meta(db)["scan_token"] == "card-1"
    _renew(db, _payload(prescription_meta=None))
    assert db.meds[5]["pills_remaining"] == Decimal("36") and _meta(db)["scan_token"] == "card-1"


@pytest.mark.parametrize("token", ["", "x" * 101, 5, True, ["card-1"], None])
def test_a_token_that_is_not_a_short_text_is_ignored_and_not_stored(token):
    db = FakeDB(_med(prescription_meta=json.dumps({"days": 6, "scan_token": "card-1"})))
    _renew(db, _payload(prescription_meta={"days": 5, "scan_token": token}))
    assert _meta(db)["scan_token"] == "card-1"   # the stored one stays as it is
    db = FakeDB(_med(prescription_meta=json.dumps({"days": 6})))
    _renew(db, _payload(prescription_meta={"days": 5, "scan_token": token}))
    assert "scan_token" not in _meta(db)


def test_a_token_of_a_hundred_characters_counts():
    token = "t" * 100
    db = FakeDB(_med(prescription_meta=json.dumps({"days": 6, "scan_token": token})))
    with pytest.raises(api_medications.RenewError) as refused:
        _renew(db, _undated(token))
    assert refused.value.code == "same_bag" and db.writes == []


# ── S3 (final fix wave): one renewal adds fewer than 10 000 pills ───────────

def test_a_renewal_of_ten_thousand_pills_or_more_is_refused():
    for pills in (Decimal("10000"), Decimal("25000")):
        db = FakeDB()
        before = db.state()
        with pytest.raises(api_medications.RenewError) as refused:
            _renew(db, _payload(pills_remaining=pills))
        assert refused.value.code == "no_pills" and db.writes == [] and db.state() == before
    db = FakeDB()
    assert _renew(db, _payload(pills_remaining=Decimal("9999.99")))["pills_remaining"] == 10005.99


@pytest.mark.parametrize("payload_schedule", [None, {"before_meals": True}])
def test_apply_way_keeps_the_schedule_when_the_payload_has_no_dose_time(payload_schedule):
    stored = {"morning": True, "night": True, "weekdays": [7]}
    db = FakeDB(_med(schedule_time=json.dumps(stored)))
    doses = copy.deepcopy(db.intakes)
    _renew(db, _payload(schedule_time=payload_schedule, use_before=None), apply_way=True)
    assert json.loads(db.meds[5]["schedule_time"]) == stored
    assert db.intakes == doses
    assert not any("DELETE FROM intake" in query for query, _ in db.writes)


def test_apply_way_replaces_the_schedule_when_the_payload_has_times():
    db = FakeDB()
    _renew(db, _payload(schedule_time={"noon": True}, use_before=None), apply_way=True)
    assert json.loads(db.meds[5]["schedule_time"]) == {"noon": True}
    assert _pending_after_now(db) == [(6, 12), (7, 12)]   # remade at noon up to the kept last day


# ── C: what the paper's facts keep ───────────────────────────────────────────

def test_a_kept_last_day_keeps_its_course_end():
    db = FakeDB(_med(prescription_meta=json.dumps({"date_dispensed": "2026-09-26", "course_end": "2026-10-07"})))
    _renew(db, _payload(use_before=None, prescription_meta={"date_dispensed": "2026-10-03"}))
    assert db.meds[5]["use_before"] == "2026-10-07" and _meta(db)["course_end"] == "2026-10-07"


def test_a_kept_last_day_that_was_no_course_end_gets_none():
    db = FakeDB(_med(prescription_meta=json.dumps({"date_dispensed": "2026-09-26", "course_end": "2026-10-01"})))
    _renew(db, _payload(use_before=None, prescription_meta={"date_dispensed": "2026-10-03",
                                                            "course_end": "2026-10-12"}))
    assert "course_end" not in _meta(db)


def test_a_paper_without_a_dispensing_date_leaves_the_medicine_without_one():
    """The dispensing date is a fact of the paper: the old bag's must not stay, or a second photo of the new bag
    (its date read this time) would look later than it and add the same pills twice."""
    db = FakeDB(_med(prescription_meta=json.dumps({"date_dispensed": "2026-09-28"})))
    _renew(db, _payload(prescription_meta={"days": 5}))
    assert "date_dispensed" not in _meta(db) and db.supply[0]["note"] == "續藥，5 天"


def test_a_dispensing_date_that_is_not_iso_is_not_refused_and_is_stored_as_read():
    db = FakeDB(_med(prescription_meta=json.dumps({"date_dispensed": "2026-10-03"})))
    _renew(db, _payload(prescription_meta={"date_dispensed": "114/10/03"}))
    assert _meta(db)["date_dispensed"] == "114/10/03" and db.supply[0]["note"] == "續藥"


# ── a last day that is not a real date ───────────────────────────────────────

@pytest.mark.parametrize("last_day", ["9999-99-99", "99999999999999999999年1月1日", "請於期限內服用"])
def test_a_last_day_that_is_not_a_date_is_refused(last_day):
    db = FakeDB()
    before = db.state()
    with pytest.raises(api_medications.RenewError) as refused:
        _renew(db, _payload(use_before=last_day))
    assert refused.value.code == "bad_date"
    assert db.writes == [] and db.state() == before


def test_a_printed_last_day_in_another_form_is_accepted():
    db = FakeDB()
    assert _renew(db, _payload(use_before="115年10月12日"))["use_before"] == "115年10月12日"
    assert _future_days(db) == [6, 7, 8, 9, 10, 11, 12]


def test_keys_that_are_no_paper_facts_survive_a_renewal():
    db = FakeDB(_med(prescription_meta=json.dumps({"demo": True, "date_dispensed": "2026-09-26",
                                                   "printed_use_before": "2027-01-01", "hospital": "舊醫院"})))
    _renew(db, _payload())
    assert _meta(db) == {"demo": True, "date_dispensed": "2026-10-03", "days": 5, "course_end": "2026-10-12"}


# ── D: nothing raises after the first write except the database ─────────────

@pytest.mark.parametrize("days", [10 ** 400, 1e308, float("inf"), 5.5, "5", True])
def test_odd_days_never_raise_and_stay_out_of_the_note(days):
    db = FakeDB()
    _renew(db, _payload(prescription_meta={"date_dispensed": "2026-10-03", "days": days}))
    assert db.supply[0]["note"] == "續藥 2026-10-03"


def test_a_failure_on_bad_data_comes_before_the_first_write(monkeypatch):
    def broken(meta):
        raise ValueError("bad paper")

    monkeypatch.setattr(api_medications, "_renew_note", broken)
    db = FakeDB()
    with pytest.raises(ValueError):
        _renew(db, _payload())
    assert db.writes == []


# ── refusals ─────────────────────────────────────────────────────────────────

REFUSALS = [
    ("not_found", {}, {"u_id": 8}, {}),
    ("archived", {"is_active": False}, {}, {}),
    ("same_bag", {"prescription_meta": json.dumps({"date_dispensed": "2026-10-03"})}, {}, {}),
    ("no_pills", {}, {}, {"pills_remaining": Decimal("0")}),
    ("no_pills", {"pills_remaining": Decimal("999999.00")}, {}, {"pills_remaining": Decimal("1")}),
    ("no_pills", {}, {}, {"pills_remaining": Decimal("10000")}),
    ("bad_date", {}, {}, {"use_before": "9999-99-99"}),
    ("bad_date", {}, {}, {"use_before": "99999999999999999999年1月1日"}),
]


@pytest.mark.parametrize("code, stored, call, fields", REFUSALS)
@pytest.mark.parametrize("apply_way", [False, True])
def test_every_refusal_writes_nothing(code, stored, call, fields, apply_way):
    db = FakeDB(_med(**stored))
    before = db.state()
    with pytest.raises(api_medications.RenewError) as refused:
        _renew(db, _other_way(**fields) if apply_way else _payload(**fields), apply_way=apply_way, **call)
    assert refused.value.code == code
    assert db.writes == [] and db.state() == before


# ── the route ────────────────────────────────────────────────────────────────

def _route(monkeypatch, db, payload, *, u_id=7, apply_way=False):
    monkeypatch.setattr(api_medications, "get_pool", lambda: FakePool(db))
    return asyncio.run(api_medications.renew(5, payload, apply_way, {"u_id": u_id}))


@pytest.mark.parametrize("code, stored, call, fields, status", [
    ("not_found", {}, {"u_id": 8}, {}, 404),
    ("archived", {"is_active": False}, {}, {}, 409),
    ("same_bag", {"prescription_meta": json.dumps({"date_dispensed": "2026-10-03"})}, {}, {}, 409),
    ("no_pills", {}, {}, {"pills_remaining": Decimal("0")}, 422),
    ("bad_date", {}, {}, {"use_before": "9999-99-99"}, 422),
])
def test_the_route_maps_the_errors(monkeypatch, code, stored, call, fields, status):
    db = FakeDB(_med(**stored))
    response = _route(monkeypatch, db, _payload(**fields), **call)
    assert response.status_code == status
    assert json.loads(response.body) == {"detail": code}
    assert db.writes == []


def test_the_route_renews_plainly_unless_apply_way(monkeypatch):
    db = FakeDB()
    assert _route(monkeypatch, db, _other_way()) == {"id": 5, "pills_remaining": 21.0, "use_before": "2026-10-12"}
    assert db.meds[5]["dosage"] == "500mg"
    assert _pending_after_now(db) == [(day, 8) for day in range(6, 13)]   # the stored schedule: morning only
    db = FakeDB()
    _route(monkeypatch, db, _other_way(), apply_way=True)
    assert db.meds[5]["dosage"] == "1000mg"


def test_the_route_answers_not_found_for_an_unknown_user(monkeypatch):
    db = FakeDB()
    monkeypatch.setattr(api_medications, "get_pool", lambda: FakePool(db))

    async def no_user(user):
        return None

    monkeypatch.setattr(api_medications, "_get_u_id", no_user)
    response = asyncio.run(api_medications.renew(5, _payload(), False, {"sub": "unknown"}))
    assert (response.status_code, json.loads(response.body)) == (404, {"detail": "not_found"})
    assert db.writes == []


def test_the_route_depends_on_consent_and_takes_apply_way_as_a_query():
    route = next(r for r in api_medications.router.routes if r.path == "/api/medications/{med_id}/renew")
    assert route.methods == {"POST"}
    assert api_medications.get_consented_user in [d.call for d in route.dependant.dependencies]
    assert [p.name for p in route.dependant.query_params] == ["apply_way"]
    assert route.dependant.query_params[0].field_info.default is False
