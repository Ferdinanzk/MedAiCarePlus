"""Task 4 of docs/superpowers/plans/2026-11-08-line-medicine-photo.md: the patient's Save all press saves exactly what
the Scan page would save, once, in one transaction."""

import asyncio
import base64
import copy
import datetime
import hashlib
import hmac
import json
import logging
import re
import sys
import types
import uuid
from decimal import Decimal
from pathlib import Path

import pytest

_asyncpg_stub = types.ModuleType("asyncpg")
_asyncpg_stub.Pool = object
sys.modules.setdefault("asyncpg", _asyncpg_stub)

from starlette.requests import Request  # noqa: E402

from app.routers import api_medications, api_notify  # noqa: E402
from app.services import dose_confirmation, line_photo, memory  # noqa: E402

UTC = datetime.timezone.utc
PATIENT = "U-patient-4711"
OTHER = "U-someone-else-0042"
TOKEN = "RT-token-0815"
GOLDEN = {case["name"]: case for case in json.loads(
    (Path(__file__).parent / "scan_parity.json").read_text(encoding="utf-8"))["cases"]}
RECEIPT = GOLDEN["receipt dispensed 3 Oct: every course runs"]
REAL_LOCAL_TODAY = memory.local_today


# ── fakes ────────────────────────────────────────────────────────────────────

class FakeDB:
    """One database shared by every connection: a row lock per draft, the advisory transaction lock, and a rollback
    on an exception. `log` records the statements in the order they ran."""

    def __init__(self):
        self.users = {7: {"line_id": PATIENT, "user_active": True}}
        self.drafts = {}
        self.meds = []          # medication rows by column name; a name alone is a medicine added by hand
        self.inserts = []       # the INSERT INTO medication args
        self.intakes = []
        self.supply = []        # medication_supply rows
        self.outbox = []
        self.consent = {7: True}
        self.fail_insert_at = None
        self.fail_supply_for = None   # a med_id whose refill record fails to write
        self.locks = {}         # ("draft", id) or ("press", namespace, u_id): an asyncio.Lock held to the commit
        self.log = []

    def lock(self, key):
        return self.locks.setdefault(key, asyncio.Lock())

    def state(self):
        return copy.deepcopy((self.drafts, self.meds, self.inserts, self.intakes, self.supply, self.outbox))

    def restore(self, state):
        self.drafts, self.meds, self.inserts, self.intakes, self.supply, self.outbox = state

    def med(self, med_id):
        return next(m for m in self.meds if m.get("med_id") == med_id)


EVERY_MEAL = {"morning": True, "noon": True, "night": True, "bedtime": False, "before_meals": False,
              "after_meals": True}
# What `_active_medicines` selects: the medicine row's keys of scan_rules.active_medicine_of.
SELECTED = ("med_id AS id", "med_name AS name", "dosage", "dose_form", "units_per_dose", "schedule_time",
            "use_before", "pills_remaining", "prescription_meta", "min_interval_minutes", "max_daily_doses")
TZ = api_medications._MEDCARE_TZ
NOW = datetime.datetime(2026, 10, 4, 10, 0, tzinfo=TZ)   # the fake database's NOW() and the dose generator's clock


def _active(name, **changes):
    """A medicine the patient has, as the medication table holds it (JSONB as text, NUMERIC as Decimal): 6 left,
    a course from a bag dispensed 26 Sep that ends 7 Oct, taken as `_med` says."""
    med = {"u_id": 7, "med_id": 5, "med_name": name, "dosage": "500mg", "dose_form": "solid_oral",
           "units_per_dose": Decimal("1.00"), "schedule_time": json.dumps(EVERY_MEAL), "use_before": "2026-10-07",
           "pills_remaining": Decimal("6.00"), "is_active": True, "min_interval_minutes": None,
           "max_daily_doses": None, "instructions": None, "warning": None, "pill_description": None,
           "prescription_meta": json.dumps({"date_dispensed": "2026-09-26", "days": 6, "course_end": "2026-10-07"})}
    med.update(changes)
    return med


def _row(med, columns):
    defaults = {"med_id": 1, "dosage": None, "dose_form": None, "units_per_dose": Decimal("1.00"),
                "schedule_time": None, "use_before": None, "pills_remaining": Decimal("0.00"),
                "prescription_meta": None, "is_active": True, "min_interval_minutes": None, "max_daily_doses": None}
    return {column: med.get(column, defaults.get(column)) for column in columns}


class FakeConn:
    def __init__(self, db):
        self.db = db
        self.held = []          # the locks this transaction holds
        self.in_transaction = False

    def transaction(self):
        conn = self

        class Transaction:
            async def __aenter__(self):
                conn.in_transaction = True
                self.saved = conn.db.state()

            async def __aexit__(self, exc_type, exc, tb):
                if exc_type is not None:
                    conn.db.restore(self.saved)
                conn.in_transaction = False
                while conn.held:   # every lock of the transaction ends with it
                    conn.held.pop().release()
                return False

        return Transaction()

    async def _take(self, key):
        lock = self.db.lock(key)
        await lock.acquire()
        self.held.append(lock)

    async def fetchrow(self, query, *args):
        if "FROM medication" in query:   # renew_medication's row lock on the medicine
            assert "med_id=$1 AND u_id=$2" in query and query.rstrip().endswith("FOR UPDATE") and self.in_transaction
            self.db.log.append(("medicine FOR UPDATE", args[0]))
            med = next((m for m in self.db.meds if m.get("med_id") == args[0] and m["u_id"] == args[1]), None)
            return _row(med, ("pills_remaining", "use_before", "is_active", "schedule_time", "prescription_meta",
                              "dosage", "dose_form", "units_per_dose", "min_interval_minutes", "max_daily_doses",
                              "instructions", "warning", "pill_description")) if med else None
        assert "FROM line_photo_draft d" in query and 'JOIN "user" u USING (u_id)' in query, query
        assert "d.draft_id = $1" in query and query.rstrip().endswith("FOR UPDATE OF d"), query
        assert self.in_transaction
        await self._take(("draft", args[0]))
        self.db.log.append(("draft FOR UPDATE",))
        draft = self.db.drafts.get(args[0])
        if draft is None:
            return None
        user = self.db.users[draft["u_id"]]
        return {**draft, "line_id": user["line_id"], "user_active": user["user_active"]}

    async def fetch(self, query, *args):
        if "FROM medication" in query:
            assert "u_id = $1" in query and "is_active IS NOT FALSE" in query
            for column in SELECTED:
                assert column in query, column
            locked = "FOR UPDATE" in query
            # The rows come (and a press locks them) in med_id order, so two presses never lock them crosswise.
            assert query.rstrip().endswith("ORDER BY med_id FOR UPDATE" if locked else "ORDER BY med_id"), query
            self.db.log.append(("medicines FOR UPDATE",) if locked else ("medicines",))
            keys = ("med_id", "med_name") + SELECTED[2:]
            rows = [m for m in self.db.meds if m["u_id"] == args[0] and m.get("is_active") is not False]
            return [dict(zip(("id", "name") + SELECTED[2:], _row(m, keys).values()))
                    for m in sorted(rows, key=lambda m: m.get("med_id", 1))]
        raise AssertionError(query)

    async def fetchval(self, query, *args):
        if "INSERT INTO medication" in query:
            assert self.in_transaction
            await asyncio.sleep(0)   # let a second press reach the row lock meanwhile
            if self.db.fail_insert_at is not None and len(self.db.inserts) + 1 == self.db.fail_insert_at:
                raise RuntimeError("the database went away")
            self.db.inserts.append(args)
            self.db.log.append(("insert medication",))
            self.db.meds.append({"u_id": args[0], "med_id": 100 + len(self.db.inserts), "med_name": args[1],
                                 "dosage": args[2], "pills_remaining": args[4], "use_before": args[8],
                                 "is_active": args[9], "schedule_time": args[10], "prescription_meta": args[11],
                                 "dose_form": args[12], "units_per_dose": args[13], "min_interval_minutes": args[14],
                                 "max_daily_doses": args[15]})
            return 100 + len(self.db.inserts)
        if "INSERT INTO notification_outbox" in query:
            dedupe_key, u_id, contact_id, line_id, kind, priority, payload = args
            if any(r["dedupe_key"] == dedupe_key for r in self.db.outbox):
                return None
            self.db.outbox.append({"dedupe_key": dedupe_key, "u_id": u_id, "recipient_line_id": line_id,
                                   "kind": kind, "priority": priority, "payload": json.loads(payload)})
            return len(self.db.outbox)
        raise AssertionError(query)

    async def execute(self, query, *args):
        assert self.in_transaction
        if "pg_advisory_xact_lock" in query:   # the patient's press lock, held to the end of the transaction
            assert query.strip() == "SELECT pg_advisory_xact_lock($1, $2)", query
            self.db.log.append(("press lock",) + args)
            await self._take(("press",) + args)
            return
        if query.lstrip().startswith("UPDATE medication"):   # renew_medication's write
            assert "WHERE med_id=$1 AND u_id=$2" in query
            self.db.log.append(("update medication", args[0]))
            med = self.db.med(args[0])
            assert med["u_id"] == args[1]
            for part in re.search(r"SET (.*?) WHERE", query, re.S).group(1).split(","):
                column, place = (piece.strip() for piece in part.split("="))
                med[column] = args[int(place.lstrip("$")) - 1]
            return
        if "INSERT INTO medication_supply" in query:
            u_id, med_id, quantity, note = args
            if med_id == self.db.fail_supply_for:
                raise RuntimeError("the database went away")
            self.db.log.append(("supply", med_id))
            self.db.supply.append({"u_id": u_id, "med_id": med_id, "quantity": quantity, "note": note})
            return
        if "DELETE FROM intake" in query:   # the renewal's future doses, made again: as PostgreSQL runs it
            assert "intake_stats IN ('pending', 'missed')" in query and "intake_time_stamp > NOW()" in query
            assert "WHERE med_id=$1 AND u_id=$2" in query
            self.db.intakes = [row for row in self.db.intakes if not (
                row["med_id"] == args[0] and row["u_id"] == args[1] and row["status"] in ("pending", "missed")
                and row["at"] > NOW)]
            return
        assert "WHERE draft_id = $1" in query
        self.db.log.append(("update draft",))
        if "UPDATE line_photo_draft SET status = 'discarded', result = NULL" in query:
            self.db.drafts[args[0]].update(status="discarded", result=None)
            return
        if "UPDATE line_photo_draft SET result = $2::jsonb" in query:
            json.loads(args[1])
            self.db.drafts[args[0]].update(result=args[1])
            return
        assert "UPDATE line_photo_draft SET status = 'saved', saved_at = NOW()" in query, query
        self.db.drafts[args[0]].update(status="saved", saved_at=datetime.datetime.now(UTC))

    async def executemany(self, query, rows):
        """Like the real table: no unique constraint on (u_id, med_id, time), so only the statement's own
        NOT EXISTS keeps a time from getting a second row."""
        assert "INSERT INTO intake" in query and self.in_transaction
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


@pytest.fixture
def env(monkeypatch):
    db = FakeDB()
    replies = []
    wakes = []
    consent_reads = []

    service = types.SimpleNamespace(reply_text=lambda token, to, text: replies.append((token, to, text)))

    async def fetch_state(conn, u_id):
        consent_reads.append((conn.in_transaction, u_id))
        return {"core": {"granted": db.consent.get(u_id, False),
                         "terms_version": line_photo.consent_service.config.TERMS_VERSION}}

    async def no_cached_state(u_id):
        raise AssertionError("Save all reads consent inside its transaction, never from the cache")

    monkeypatch.setattr(line_photo, "get_pool", lambda: FakePool(db))
    monkeypatch.setattr(line_photo.LineService, "get_instance", classmethod(lambda cls: service))
    monkeypatch.setattr(line_photo.consent_service, "fetch_state", fetch_state)
    monkeypatch.setattr(line_photo.consent_service, "get_state", no_cached_state)
    monkeypatch.setattr(line_photo.outbox, "wake", lambda: wakes.append(1))
    monkeypatch.setattr(line_photo.memory, "local_today", lambda: datetime.date(2026, 10, 4))
    generate = api_medications._generate_intake_schedule

    async def at_now(conn, med_id, u_id, schedule_time, use_before, start_at=None):
        await generate(conn, med_id, u_id, schedule_time, use_before, start_at=NOW)

    monkeypatch.setattr(api_medications, "_generate_intake_schedule", at_now)   # the doses made on the test's day
    return types.SimpleNamespace(db=db, replies=replies, wakes=wakes, consent_reads=consent_reads)


def _draft(db, result, status="pending", hours_left=20.0, u_id=7):
    draft_id = str(uuid.uuid4())
    now = datetime.datetime.now(UTC)
    db.drafts[draft_id] = {"draft_id": draft_id, "u_id": u_id, "line_message_id": f"MSG-{draft_id[:8]}",
                           "status": status, "result": json.dumps(result, ensure_ascii=False) if result else None,
                           "error_code": None, "created_at": now - datetime.timedelta(hours=1),
                           "expires_at": now + datetime.timedelta(hours=hours_left), "saved_at": None}
    return draft_id


def _press(db, draft_id, sender=PATIENT, at=None, token=TOKEN, sign=None):
    received_at = at or datetime.datetime(2026, 10, 4, 3, 0, tzinfo=UTC)

    async def run():
        async with FakePool(db).acquire() as conn:
            return await line_photo.handle_save(
                conn, (sign or line_photo.sign_save)(draft_id), sender, token, received_at)

    return asyncio.run(run())


def _discard(db, draft_id, **how):
    return _press(db, draft_id, sign=line_photo.sign_discard, **how)


def _change(db, draft_id, **how):
    return _press(db, draft_id, sign=line_photo.sign_change, **how)


def _texts(row):
    """The answer's text messages (a partial answer can be followed by the list's text)."""
    return [message["text"] for message in row["payload"]["messages"] if message["type"] == "text"]


def _labels(row):
    """The button labels of the answer's last message, or [] when it has no buttons."""
    last = row["payload"]["messages"][-1]
    return [action["label"] for action in last["template"]["actions"]] if last["type"] == "template" else []


def _med(name, **changes):
    med = {"med_name": name, "dosage": "500mg", "quantity": "15 錠", "pill_count": 15, "unit": "錠",
           "frequency_text": "一天3次", "instructions": "一天3次", "times_per_day": 3, "max_per_day": None,
           "interval_hours": None, "days": 5, "amount_each_intake": "1錠", "units_per_dose": 1.0, "form": "tablet",
           "dose_form": "solid_oral", "as_needed": False,
           "schedule_time": {"morning": True, "noon": True, "night": True, "bedtime": False,
                             "before_meals": False, "after_meals": True},
           "schedule_source": "text", "stock": 15, "total_intake": "N/A", "intake_time_label": "N/A",
           "warning": "N/A", "pill_description": "N/A", "clinical_uses": "N/A", "manufacturer": "N/A"}
    med.update(changes)
    return med


def _result(*meds, dispensed="2026-10-03"):
    return {"date_dispensed": dispensed, "visit_date": dispensed, "use_before": "N/A", "medications": list(meds)}


def _expected_args(payload):
    """What POST /api/medications stores for the page's payload (its INSERT, in its argument order)."""
    return (7, payload["name"].strip(), payload["dosage"], payload["total_pills"],
            Decimal(str(payload["pills_remaining"])), payload["instructions"], payload["warning"],
            payload["pill_description"], payload["use_before"], payload["is_active"],
            payload["schedule_time"], payload["prescription_meta"], payload["dose_form"],
            Decimal(str(payload["units_per_dose"])), payload.get("min_interval_minutes"),
            payload.get("max_daily_doses"))


def _decoded(args):
    args = list(args)
    args[10] = json.loads(args[10]) if args[10] is not None else None
    args[11] = json.loads(args[11]) if args[11] is not None else None
    return tuple(args)


# ── the insert, lifted out of POST /api/medications ─────────────────────────

def test_create_medication_still_inserts_the_same_row(monkeypatch):
    payload = api_medications.MedicationPayload(**RECEIPT["expected"]["payloads"][0])
    created, lifted = FakeDB(), FakeDB()
    route_conn, direct_conn = FakeConn(created), FakeConn(lifted)
    route_conn.in_transaction = direct_conn.in_transaction = True   # the fake insists; the route itself has none
    monkeypatch.setattr(api_medications, "get_pool",
                        lambda: types.SimpleNamespace(acquire=lambda: _Same(route_conn)))

    from_route = asyncio.run(api_medications.create_medication(payload, {"u_id": 7}))
    from_helper = asyncio.run(api_medications.insert_medication(direct_conn, 7, payload))

    assert from_route == from_helper == {
        "id": 101, "name": "VITACOBAL CAPSULES 0", "dose_form": "solid_oral", "units_per_dose": 1.0,
        "min_interval_minutes": None, "max_daily_doses": None}
    assert created.inserts == lifted.inserts
    assert _decoded(lifted.inserts[0]) == _expected_args(RECEIPT["expected"]["payloads"][0])


class _Same:
    def __init__(self, conn):
        self.conn = conn

    async def __aenter__(self):
        return self.conn

    async def __aexit__(self, *exc):
        return False


# ── Save all ─────────────────────────────────────────────────────────────────

def test_save_all_by_the_owner_saves_every_savable_medicine(env, caplog):
    caplog.set_level(logging.INFO)
    draft_id = _draft(env.db, RECEIPT["result"])
    at = datetime.datetime(2026, 10, 4, 3, 0, tzinfo=UTC)
    assert _press(env.db, draft_id, at=at) == "saved"

    payloads = RECEIPT["expected"]["payloads"]
    assert [_decoded(args) for args in env.db.inserts] == [_expected_args(p) for p in payloads]
    assert env.db.drafts[draft_id]["status"] == "saved" and env.db.drafts[draft_id]["saved_at"] is not None
    [row] = env.db.outbox
    assert row["dedupe_key"] == f"line_photo:{draft_id}:save:{at.isoformat()}"
    assert (row["u_id"], row["recipient_line_id"], row["kind"], row["priority"]) == (7, PATIENT, "line_photo", 1)
    assert row["payload"]["reply_token"] == TOKEN
    assert _texts(row) == ["已儲存 3 種藥。/ Saved 3 medicines."]
    assert env.wakes and env.replies == []
    assert env.consent_reads == [(True, 7)]

    lines = [r.getMessage() for r in caplog.records if "[LINE] photo save" in r.getMessage()]
    assert lines == ["[LINE] photo save: saved"]
    logged = caplog.text
    for secret in (PATIENT, TOKEN, draft_id, "VITACOBAL", "GASTRO", "OTOMYX"):
        assert secret not in logged


@pytest.mark.parametrize("case", ["someone_else", "no_row", "inactive"])
def test_save_all_by_someone_else_saves_nothing(env, case):
    draft_id = _draft(env.db, RECEIPT["result"])
    sender = PATIENT
    if case == "someone_else":
        sender = OTHER
    elif case == "no_row":
        draft_id = str(uuid.uuid4())
    else:
        env.db.users[7]["user_active"] = False
    _press(env.db, draft_id, sender=sender)
    assert env.db.inserts == [] and env.db.intakes == [] and env.db.outbox == []
    assert env.replies == [(TOKEN, sender, line_photo.EXPIRED_TEXT)]
    if case != "no_row":
        assert env.db.drafts[draft_id]["status"] == "pending"


def test_second_press_says_already_saved(env):
    draft_id = _draft(env.db, RECEIPT["result"])
    _press(env.db, draft_id, at=datetime.datetime(2026, 10, 4, 3, 0, tzinfo=UTC))
    assert _press(env.db, draft_id, at=datetime.datetime(2026, 10, 4, 3, 1, tzinfo=UTC)) == "already"
    assert len(env.db.inserts) == 3
    assert [_texts(row) for row in env.db.outbox] == [["已儲存 3 種藥。/ Saved 3 medicines."],
                                                       ["已經儲存過了。/ Already saved."]]


@pytest.mark.parametrize("status, hours_left", [("pending", -0.01), ("failed", 20), ("reading", 20),
                                                ("refused", 20)])
def test_after_24_hours_says_expired(env, status, hours_left):
    draft_id = _draft(env.db, RECEIPT["result"], status=status, hours_left=hours_left)
    assert _press(env.db, draft_id) == "expired"
    assert env.db.inserts == []
    assert env.db.drafts[draft_id]["status"] == status
    [row] = env.db.outbox
    assert _texts(row) == ["這份清單已過期，請重新傳送照片。/ This list has expired. Please send the photo again."]
    assert row["kind"] == "line_photo" and row["priority"] == 1 and env.replies == []


def test_save_all_skips_duplicates_and_problems_and_names_them(env, monkeypatch):
    # The same bag as the medicine the patient already has (both dispensed on 3 Oct).
    env.db.meds.append(_active("Panadol", prescription_meta=json.dumps({"date_dispensed": "2026-10-03"})))
    env.db.meds.append({"u_id": 7, "med_name": "OLDMED", "is_active": False})   # archived: no duplicate
    result = _result(_med("PANADOL"), _med("LOWSTOCK", stock=0), _med("BADUNITS"), _med("OLDMED"), _med("GOOD"))
    real = line_photo.scan_rules.medication_payload

    def payload(draft, res):   # a payload the API's own validation refuses
        made = real(draft, res)
        return {**made, "units_per_dose": 0} if made["name"] == "BADUNITS" else made

    monkeypatch.setattr(line_photo.scan_rules, "medication_payload", payload)
    draft_id = _draft(env.db, result)
    at = datetime.datetime(2026, 10, 4, 3, 0, tzinfo=UTC)
    assert _press(env.db, draft_id, at=at) == "partial"
    assert [args[1] for args in env.db.inserts] == ["OLDMED", "GOOD"]
    left = "還有 2 種藥等您在 App 的掃描頁檢查。/ 2 more to check on the Scan page in the app."
    [row] = env.db.outbox
    # The answer comes first (BADUNITS, refused only by this test's payload, still looks savable on the fresh list
    # that follows it).
    assert _texts(row)[0] == ("已儲存 2 種藥。/ Saved 2 medicines.\n"
                              "PANADOL（已在清單中 / already saved）\n"
                              "LOWSTOCK（請在 App 檢查 / check in the app）\n"
                              "BADUNITS（請在 App 檢查 / check in the app）\n" + left)
    # The session stays open for the two that need a check: the dashboard still announces it, and the draft
    # keeps only those two (the paper's own fields stay).
    draft = env.db.drafts[draft_id]
    assert draft["status"] == "pending" and draft["saved_at"] is None
    kept = json.loads(draft["result"])
    assert [med["med_name"] for med in kept["medications"]] == ["LOWSTOCK", "BADUNITS"]
    assert kept["med_name"] == "LOWSTOCK" and kept["date_dispensed"] == result["date_dispensed"]
    assert all("medications" not in med for med in kept["medications"])

    # Whatever happened to the saved ones meanwhile (renamed, archived, deleted in the app), a second press can
    # never save them again: they are no longer on the draft.
    env.db.meds.clear()
    assert _press(env.db, draft_id, at=at + datetime.timedelta(minutes=1)) == "partial"
    assert [args[1] for args in env.db.inserts] == ["OLDMED", "GOOD"]
    assert _texts(env.db.outbox[1])[0] == ("沒有新的藥需要儲存。/ Nothing new to save.\n"
                                           "LOWSTOCK（請在 App 檢查 / check in the app）\n"
                                           "BADUNITS（請在 App 檢查 / check in the app）\n" + left)
    assert [med["med_name"] for med in json.loads(env.db.drafts[draft_id]["result"])["medications"]] == [
        "LOWSTOCK", "BADUNITS"]


def test_a_partial_save_of_an_older_single_medicine_result_keeps_it(env):
    # An OCR answer without `medications` (an older server): the one medicine is the top level itself.
    single = {**_med("LOWSTOCK", stock=0), "date_dispensed": "2026-10-03", "visit_date": "2026-10-03",
              "use_before": "N/A"}
    draft_id = _draft(env.db, single)
    assert _press(env.db, draft_id) == "partial"
    kept = json.loads(env.db.drafts[draft_id]["result"])
    assert [med["med_name"] for med in kept["medications"]] == ["LOWSTOCK"] and kept["med_name"] == "LOWSTOCK"


def test_discard_all_after_a_partial_save_does_not_say_nothing_was_saved(env):
    draft_id = _draft(env.db, _result(_med("GOOD"), _med("LOWSTOCK", stock=0)))
    at = datetime.datetime(2026, 10, 4, 3, 0, tzinfo=UTC)
    assert _press(env.db, draft_id, at=at) == "partial"
    assert _discard(env.db, draft_id, at=at + datetime.timedelta(minutes=1)) == "discarded"
    assert [m["med_name"] for m in env.db.meds] == ["GOOD"]          # the saved one stays
    answer = _texts(env.db.outbox[1])[0]
    assert answer == "已刪除這份清單。已經儲存的藥不受影響。/ This list was discarded. Medicines already saved stay as they are."
    assert "沒有儲存" not in answer and "No medicine" not in answer


def test_the_left_out_answer_links_to_the_app_when_its_address_is_set(env, monkeypatch):
    monkeypatch.setattr(line_photo, "APP_LINK_URL", "http://medcare.lan:8080")
    draft_id = _draft(env.db, _result(_med("LOWSTOCK", stock=0), _med("GOOD")))
    assert _press(env.db, draft_id) == "partial"
    assert _texts(env.db.outbox[0])[0].split("\n")[-2:] == [
        "還有 1 種藥等您在 App 的掃描頁檢查。/ 1 more to check on the Scan page in the app.",
        "http://medcare.lan:8080/scan"]


def test_the_same_medicine_twice_on_one_photo_is_saved_once(env):
    draft_id = _draft(env.db, _result(_med("SAME"), _med("SAME")))
    assert _press(env.db, draft_id) == "saved"   # the second line is dropped, not left for a check
    assert [args[1] for args in env.db.inserts] == ["SAME"]
    [row] = env.db.outbox
    assert _texts(row) == ["已儲存 1 種藥。/ Saved 1 medicine.\nSAME（照片上重複 / twice on the photo）"]
    assert env.db.drafts[draft_id]["status"] == "saved"


def test_one_name_with_the_strength_read_on_one_line_only_is_saved_once(env):
    # R1 (final fix wave): 5mg on the first line, no strength read on the second: printed twice, not two medicines.
    result = _result(_med("SAME", dosage="5mg"), _med("SAME", dosage="N/A"))
    text, _ = line_photo.list_messages(result, "2026-10-04", [], str(uuid.uuid4()))
    assert text["text"].split("\n")[2].startswith("2. SAME：") and text["text"].split("\n")[2].endswith("（照片上重複）")
    draft_id = _draft(env.db, result)
    assert _press(env.db, draft_id) == "saved"
    assert [(args[1], args[2]) for args in env.db.inserts] == [("SAME", "5mg")]
    [row] = env.db.outbox
    assert _texts(row) == ["已儲存 1 種藥。/ Saved 1 medicine.\nSAME（照片上重複 / twice on the photo）"]


def test_an_unread_strength_between_two_read_ones_never_drops_a_read_one(env):
    # R1 corrected: 5mg / unread / 10mg is two medicines; only the unread line is printed twice.
    result = _result(_med("SAME", dosage="5mg"), _med("SAME", dosage="N/A"), _med("SAME", dosage="10mg"))
    text, _ = line_photo.list_messages(result, "2026-10-04", [], str(uuid.uuid4()))
    lines = text["text"].split("\n")[1:4]
    assert [line.endswith(line_photo.REPEATED_MARK) for line in lines] == [False, True, False]
    draft_id = _draft(env.db, result)
    assert _press(env.db, draft_id) == "saved"
    assert [(args[1], args[2]) for args in env.db.inserts] == [("SAME", "5mg"), ("SAME", "10mg")]
    [row] = env.db.outbox
    assert _texts(row) == ["已儲存 2 種藥。/ Saved 2 medicines.\nSAME（照片上重複 / twice on the photo）"]


def test_a_saved_medicine_keeps_its_limits_for_the_next_read(env):
    # The fake keeps what insert_medication writes: since R2 the next sort reads the two limits.
    draft_id = _draft(env.db, _result(_med("RANGE", max_per_day=4)))
    assert _press(env.db, draft_id) == "saved"
    [med] = env.db.meds
    assert (med["min_interval_minutes"], med["max_daily_doses"]) == (None, 4)


def test_save_all_keeps_and_names_a_new_line_past_its_own_date(env):
    # L3: a new medicine whose own use-before date has passed is never inserted; it stays on the list, named.
    draft_id = _draft(env.db, _result(_med("GOOD"), _med("OLDBOX", med_use_before="2026-10-01")))
    assert _press(env.db, draft_id) == "partial"
    assert [args[1] for args in env.db.inserts] == ["GOOD"]
    [row] = env.db.outbox
    assert _texts(row)[0] == ("已儲存 1 種藥。/ Saved 1 medicine.\nOLDBOX（藥品已過期 / past its date）\n"
                              "還有 1 種藥等您在 App 的掃描頁檢查。/ 1 more to check on the Scan page in the app.")
    assert env.db.drafts[draft_id]["status"] == "pending" and _kept(env, draft_id) == ["OLDBOX"]


def test_save_all_rechecks_consent(env):
    env.db.consent[7] = False
    draft_id = _draft(env.db, RECEIPT["result"])
    assert _press(env.db, draft_id) == "consent"
    assert env.db.inserts == [] and env.db.drafts[draft_id]["status"] == "pending"
    [row] = env.db.outbox
    assert _texts(row) == ["請先打開 App 並同意使用條款。/ Please open the app and accept the terms first."]
    assert env.consent_reads == [(True, 7)]


def test_save_all_uses_the_taipei_date(env, monkeypatch):
    class Clock(datetime.datetime):
        @classmethod
        def now(cls, tz=None):
            moment = datetime.datetime(2026, 10, 4, 16, 30, tzinfo=UTC)   # 10-05 00:30 in Taipei
            return moment.astimezone(tz) if tz else moment.replace(tzinfo=None)

    monkeypatch.setattr(memory, "local_today", REAL_LOCAL_TODAY)   # the real one, on a fixed clock
    monkeypatch.setattr(memory.config, "MEDCARE_TIMEZONE", "Asia/Taipei")
    monkeypatch.setattr(memory, "datetime", Clock)
    # ENDS4 runs 10-02..10-04: still running on the UTC date, ended on Taipei's
    draft_id = _draft(env.db, _result(_med("ENDS4", days=3), _med("ENDS6", days=5), dispensed="2026-10-02"))
    _press(env.db, draft_id)
    assert [args[1] for args in env.db.inserts] == ["ENDS6"]
    [row] = env.db.outbox
    assert _texts(row) == ["已儲存 1 種藥。/ Saved 1 medicine.\nENDS4（療程已結束 / course ended）\n"
                           "還有 1 種藥等您在 App 的掃描頁檢查。/ 1 more to check on the Scan page in the app."]


def test_save_all_zero_and_one_wording(env):
    # Nothing new: everything on the list was saved meanwhile (on the Scan page, say). The draft is still done.
    env.db.meds.append(_active("PANADOL", prescription_meta=json.dumps({"date_dispensed": "2026-10-03"})))
    nothing = _draft(env.db, _result(_med("PANADOL"), _med("Panadol")))
    assert _press(env.db, nothing, at=datetime.datetime(2026, 10, 4, 3, 0, tzinfo=UTC)) == "saved"
    assert env.db.inserts == [] and env.db.drafts[nothing]["status"] == "saved"

    one = _draft(env.db, _result(_med("GOOD")))
    assert _press(env.db, one, at=datetime.datetime(2026, 10, 4, 3, 1, tzinfo=UTC)) == "saved"
    assert [args[1] for args in env.db.inserts] == ["GOOD"]

    assert [_texts(row) for row in env.db.outbox] == [
        ["沒有新的藥需要儲存。/ Nothing new to save.\n"
         "PANADOL（已在清單中 / already saved）\n"
         "Panadol（照片上重複 / twice on the photo）"],
        ["已儲存 1 種藥。/ Saved 1 medicine."]]


def test_a_failed_insert_rolls_back_and_says_so(env, caplog):
    caplog.set_level(logging.INFO)
    env.db.fail_insert_at = 2
    draft_id = _draft(env.db, RECEIPT["result"])
    at = datetime.datetime(2026, 10, 4, 3, 0, tzinfo=UTC)
    assert _press(env.db, draft_id, at=at) == "failed"
    assert env.db.inserts == [] and env.db.intakes == [] and env.db.meds == []
    assert env.db.drafts[draft_id]["status"] == "pending"
    [row] = env.db.outbox
    assert row["dedupe_key"] == f"line_photo:{draft_id}:save:{at.isoformat()}"
    assert _texts(row) == ["儲存失敗，請在 App 的掃描頁再試一次。/ Couldn't save. Please try again on the Scan page in the app."]
    assert row["payload"]["reply_token"] == TOKEN and env.wakes
    lines = [r.getMessage() for r in caplog.records if "[LINE] photo save" in r.getMessage()]
    assert len(lines) == 1 and lines[0].startswith("[LINE] photo save: failed")
    assert "the database went away" not in caplog.text

    env.db.fail_insert_at = None   # the patient presses again: it saves now
    assert _press(env.db, draft_id, at=at + datetime.timedelta(seconds=5)) == "saved"
    assert len(env.db.inserts) == 3


def test_concurrent_presses_save_once(env):
    draft_id = _draft(env.db, RECEIPT["result"])
    data = line_photo.sign_save(draft_id)

    async def both():
        async def press(second):
            async with FakePool(env.db).acquire() as conn:
                return await line_photo.handle_save(
                    conn, data, PATIENT, TOKEN, datetime.datetime(2026, 10, 4, 3, 0, second, tzinfo=UTC))
        return await asyncio.gather(press(0), press(1))

    assert sorted(asyncio.run(both())) == ["already", "saved"]
    assert len(env.db.inserts) == 3
    assert sorted(_texts(row)[0] for row in env.db.outbox) == ["已儲存 3 種藥。/ Saved 3 medicines.",
                                                               "已經儲存過了。/ Already saved."]


def test_a_cut_down_list_keeps_the_papers_count(env):
    # A bag of two medicines whose paper date has passed: it belongs to neither medicine, so it blocks neither,
    # also once the list is cut down to the one left.
    result = {**_result(_med("GOOD"), _med("LOWSTOCK", stock=0)), "document_type": "medicine_bag",
              "use_before": "2026-10-01"}
    draft_id = _draft(env.db, result)
    at = datetime.datetime(2026, 10, 4, 3, 0, tzinfo=UTC)
    assert _press(env.db, draft_id, at=at) == "partial"
    assert [args[1] for args in env.db.inserts] == ["GOOD"]
    kept = json.loads(env.db.drafts[draft_id]["result"])
    assert [med["med_name"] for med in kept["medications"]] == ["LOWSTOCK"] and kept["medicine_count"] == 2
    [left] = line_photo._sorted_drafts(kept, "2026-10-04", [])
    assert (left["kind"], left["block"]) == ("new", None)
    assert _texts(env.db.outbox[0])[0].split("\n")[1] == "LOWSTOCK（請在 App 檢查 / check in the app）"

    # Cut again: the count already stored stays.
    assert _press(env.db, draft_id, at=at + datetime.timedelta(minutes=1)) == "partial"
    assert json.loads(env.db.drafts[draft_id]["result"])["medicine_count"] == 2
    assert _texts(env.db.outbox[1])[0].split("\n")[1] == "LOWSTOCK（請在 App 檢查 / check in the app）"


# ── Renew ────────────────────────────────────────────────────────────────────

RENEWAL = "VITACOBAL CAPSULES 0"
WAITS_FOR_SAVE = "GOOD（等您按「全部儲存」/ waits for Save all）"


def _renew(db, draft_id, **how):
    return _press(db, draft_id, sign=line_photo.sign_renew, **how)


def _renewal_bag():
    """A newer bag (dispensed 3 Oct, 15 pills for 5 days) of a medicine whose course ends 7 Oct, and GOOD, a
    medicine the patient does not have yet."""
    return _result(_med(RENEWAL), _med("GOOD"))


def _kept(env, draft_id):
    return [med["med_name"] for med in json.loads(env.db.drafts[draft_id]["result"])["medications"]]


def test_save_all_renews_nothing(env):
    env.db.meds.append(_active(RENEWAL))
    draft_id = _draft(env.db, _renewal_bag())
    assert _press(env.db, draft_id) == "partial"
    assert [args[1] for args in env.db.inserts] == ["GOOD"]
    assert env.db.med(5)["pills_remaining"] == Decimal("6.00") and env.db.supply == []
    [row] = env.db.outbox
    # The answer, then the list as it is now, so the renewal waiting has its button. The list keeps its first
    # 24 hours: the fresh list does not say it again (L1).
    assert _texts(row) == ["已儲存 1 種藥。/ Saved 1 medicine.\n"
                           "VITACOBAL CAPSULES 0（等您按「續藥」/ waits for Renew）",
                           "我讀到 1 種藥：/ I read 1 medicine:\n"
                           "1. VITACOBAL CAPSULES 0：續藥，加 15 顆，吃到 10/12\n"
                           + line_photo.FOOTER_TEXT]
    assert "24" not in _texts(row)[1]
    assert _labels(row) == [line_photo.RENEW_LABEL, line_photo.CHANGE_LABEL, line_photo.DISCARD_LABEL]
    renew = row["payload"]["messages"][-1]["template"]["actions"][0]
    assert line_photo.verify_renew(renew["data"]) == draft_id
    assert env.db.drafts[draft_id]["status"] == "pending" and _kept(env, draft_id) == [RENEWAL]


def _dose(day, hour, status="pending"):
    return {"u_id": 7, "med_id": 5, "at": datetime.datetime(2026, 10, day, hour, 0, tzinfo=TZ), "status": status}


def test_renew_renews_and_leaves_the_new_ones(env, caplog):
    caplog.set_level(logging.INFO)
    env.db.meds.append(_active(RENEWAL))
    # The old course's doses (8:00, 12:00, 20:00 to 7 Oct; NOW is 4 Oct 10:00): this morning's taken, today's noon
    # dose taken early, the rest still to come.
    env.db.intakes = [_dose(4, 8, "taken"), _dose(4, 12, "taken"), _dose(4, 20)] + [
        _dose(day, hour) for day in (5, 6, 7) for hour in (8, 12, 20)]
    draft_id = _draft(env.db, _renewal_bag())
    at = datetime.datetime(2026, 10, 4, 3, 0, tzinfo=UTC)
    assert _renew(env.db, draft_id, at=at) == "partial"

    med = env.db.med(5)
    assert med["pills_remaining"] == Decimal("21") and med["use_before"] == "2026-10-12"   # 6 + 15, 8-12 Oct
    assert json.loads(med["prescription_meta"])["date_dispensed"] == "2026-10-03"
    assert med["schedule_time"] == json.dumps(EVERY_MEAL)          # how it is taken is not touched
    # The doses were made again up to the new last day: the taken ones stay, and no time has two rows.
    times = [(row["at"].day, row["at"].hour) for row in env.db.intakes]
    assert len(times) == len(set(times))
    assert sorted(times) == [(day, hour) for day in range(4, 13) for hour in (8, 12, 20)]
    assert [row["status"] for row in env.db.intakes if row["at"].day == 4] == ["taken", "taken", "pending"]
    assert env.db.supply == [{"u_id": 7, "med_id": 5, "quantity": Decimal("15"), "note": "續藥 2026-10-03，5 天"}]
    assert env.db.inserts == []
    [row] = env.db.outbox
    assert row["dedupe_key"] == f"line_photo:{draft_id}:renew:{at.isoformat()}"
    assert (row["u_id"], row["recipient_line_id"], row["kind"]) == (7, PATIENT, "line_photo")
    assert _texts(row)[0] == "已續藥 1 種。/ Renewed 1 medicine.\n" + WAITS_FOR_SAVE
    assert _texts(row)[1].split("\n")[1] == "1. GOOD：1錠，一天 3 次（早上、中午、晚上），5 天"
    assert _labels(row) == [line_photo.SAVE_LABEL, line_photo.CHANGE_LABEL, line_photo.DISCARD_LABEL]
    assert env.db.drafts[draft_id]["status"] == "pending" and _kept(env, draft_id) == ["GOOD"]
    assert env.consent_reads == [(True, 7)]
    lines = [r.getMessage() for r in caplog.records if "[LINE] photo save" in r.getMessage()]
    assert lines == ["[LINE] photo save: partial"]
    for secret in (PATIENT, TOKEN, draft_id, "VITACOBAL", "GOOD"):
        assert secret not in caplog.text


def test_renew_then_save_all_finishes_the_session(env):
    env.db.meds.append(_active(RENEWAL))
    draft_id = _draft(env.db, _renewal_bag())
    at = datetime.datetime(2026, 10, 4, 3, 0, tzinfo=UTC)
    assert _renew(env.db, draft_id, at=at) == "partial"
    assert _press(env.db, draft_id, at=at + datetime.timedelta(minutes=1)) == "saved"
    assert [args[1] for args in env.db.inserts] == ["GOOD"] and len(env.db.supply) == 1
    assert env.db.drafts[draft_id]["status"] == "saved"
    assert _texts(env.db.outbox[1]) == ["已儲存 1 種藥。/ Saved 1 medicine."]

    # The other way round ends it too, with its own outcome.
    other = _draft(env.db, _result(_med("NEWER"), _med(RENEWAL), dispensed="2026-10-10"))
    assert _press(env.db, other, at=at + datetime.timedelta(minutes=2)) == "partial"
    assert _renew(env.db, other, at=at + datetime.timedelta(minutes=3)) == "renewed"
    assert env.db.drafts[other]["status"] == "saved"
    assert _texts(env.db.outbox[3]) == ["已續藥 1 種。/ Renewed 1 medicine."]
    assert env.db.med(5)["pills_remaining"] == Decimal("36")


def test_a_second_renew_press_adds_nothing(env):
    env.db.meds.append(_active(RENEWAL))
    draft_id = _draft(env.db, _renewal_bag())
    at = datetime.datetime(2026, 10, 4, 3, 0, tzinfo=UTC)
    assert _renew(env.db, draft_id, at=at) == "partial"
    # Still open (GOOD waits): the renewed medicine has left the list, so nothing is renewed again.
    assert _renew(env.db, draft_id, at=at + datetime.timedelta(minutes=1)) == "partial"
    assert _texts(env.db.outbox[1])[0] == "沒有可以續藥的藥。/ Nothing to renew.\n" + WAITS_FOR_SAVE
    assert _labels(env.db.outbox[1]) == [line_photo.SAVE_LABEL, line_photo.CHANGE_LABEL, line_photo.DISCARD_LABEL]
    assert env.db.med(5)["pills_remaining"] == Decimal("21") and len(env.db.supply) == 1
    # Finished: only the answer.
    assert _press(env.db, draft_id, at=at + datetime.timedelta(minutes=2)) == "saved"
    assert _renew(env.db, draft_id, at=at + datetime.timedelta(minutes=3)) == "already"
    assert _texts(env.db.outbox[3]) == [line_photo.ALREADY_TEXT]
    assert env.db.med(5)["pills_remaining"] == Decimal("21") and len(env.db.supply) == 1


def test_the_same_bag_in_a_second_session_is_refused(env):
    # Two photos of one bag, both read before any press.
    env.db.meds.append(_active(RENEWAL))
    first = _draft(env.db, _result(_med(RENEWAL)))
    second = _draft(env.db, _result(_med(RENEWAL)))
    at = datetime.datetime(2026, 10, 4, 3, 0, tzinfo=UTC)
    assert _renew(env.db, first, at=at) == "renewed"
    assert _renew(env.db, second, at=at + datetime.timedelta(minutes=1)) == "renewed"
    assert env.db.med(5)["pills_remaining"] == Decimal("21") and len(env.db.supply) == 1
    assert _texts(env.db.outbox[1]) == ["沒有可以續藥的藥。/ Nothing to renew.\n"
                                        "VITACOBAL CAPSULES 0（已在清單中 / already saved）"]
    assert env.db.drafts[second]["status"] == "saved"


def test_renew_after_the_medicine_was_archived(env, monkeypatch):
    env.db.meds += [_active(RENEWAL), _active("B12 TABLETS", med_id=6)]
    real = line_photo._active_medicines

    async def read_then_archived(conn, u_id, lock=False):
        rows = await real(conn, u_id, lock)
        # Archived between the read and the renewal. The press's read locks the rows, so the app's archive
        # waits for the press: this pins renew_medication's own refusal, the guard behind that lock.
        env.db.med(5)["is_active"] = False
        return rows

    monkeypatch.setattr(line_photo, "_active_medicines", read_then_archived)
    draft_id = _draft(env.db, _result(_med(RENEWAL), _med("B12 TABLETS")))
    assert _renew(env.db, draft_id) == "partial"
    assert env.db.med(5)["pills_remaining"] == Decimal("6.00")
    assert env.db.med(6)["pills_remaining"] == Decimal("21")
    assert [row["med_id"] for row in env.db.supply] == [6]
    assert _texts(env.db.outbox[0])[0] == (
        "已續藥 1 種。/ Renewed 1 medicine.\n"
        "VITACOBAL CAPSULES 0（請在 App 檢查 / check in the app）\n"
        "還有 1 種藥等您在 App 的掃描頁檢查。/ 1 more to check on the Scan page in the app.")
    # Archived, it is no longer a match: the fresh list offers it as a new medicine.
    assert _labels(env.db.outbox[0]) == [line_photo.SAVE_LABEL, line_photo.CHANGE_LABEL, line_photo.DISCARD_LABEL]
    assert _kept(env, draft_id) == [RENEWAL]


def test_a_renewal_that_landed_after_the_read_is_named_a_duplicate(env, monkeypatch):
    env.db.meds.append(_active(RENEWAL))
    real = line_photo._active_medicines

    async def read_then_renewed(conn, u_id, lock=False):
        rows = await real(conn, u_id, lock)
        # The same bag renewed between the read and the renewal (the press's lock makes the Scan page wait for
        # it; this pins renew_medication's own same_bag refusal): the server refuses it.
        env.db.med(5)["prescription_meta"] = json.dumps({"date_dispensed": "2026-10-03"})
        return rows

    monkeypatch.setattr(line_photo, "_active_medicines", read_then_renewed)
    draft_id = _draft(env.db, _result(_med(RENEWAL)))
    assert _renew(env.db, draft_id) == "renewed"
    assert env.db.med(5)["pills_remaining"] == Decimal("6.00") and env.db.supply == []
    assert _texts(env.db.outbox[0]) == ["沒有可以續藥的藥。/ Nothing to renew.\n"
                                        "VITACOBAL CAPSULES 0（已在清單中 / already saved）"]


def test_renew_needs_consent(env):
    env.db.consent[7] = False
    env.db.meds.append(_active(RENEWAL))
    draft_id = _draft(env.db, _renewal_bag())
    assert _renew(env.db, draft_id) == "consent"
    assert env.db.med(5)["pills_remaining"] == Decimal("6.00") and env.db.supply == [] and env.db.inserts == []
    assert env.db.drafts[draft_id]["status"] == "pending"
    assert _texts(env.db.outbox[0]) == [line_photo.CONSENT_TEXT]
    assert env.consent_reads == [(True, 7)]


def test_a_forged_renew_postback_is_ignored(env):
    env.db.meds.append(_active(RENEWAL))
    draft_id = _draft(env.db, _renewal_bag())
    data = line_photo.sign_renew(draft_id)
    assert data.startswith(f"action=line_photo_renew&id={draft_id}&s=")
    forged = line_photo.sign_save(draft_id).replace(line_photo.SAVE_ACTION, line_photo.RENEW_ACTION)
    tampered = data[:-1] + ("0" if data[-1] != "0" else "1")
    for bad in (forged, tampered, data.replace(draft_id, str(uuid.uuid4()))):
        assert line_photo.verify_renew(bad) is None
    assert line_photo.verify_save(data) is None and line_photo.verify_discard(data) is None
    assert line_photo.verify_change(data) is None

    async def run(postback):
        async with FakePool(env.db).acquire() as conn:
            return await line_photo.handle_save(conn, postback, PATIENT, TOKEN, datetime.datetime.now(UTC))

    assert asyncio.run(run(forged)) is None and asyncio.run(run(tampered)) is None
    assert env.db.supply == [] and env.db.outbox == [] and env.replies == []
    assert env.db.med(5)["pills_remaining"] == Decimal("6.00")


# ── Discard all ──────────────────────────────────────────────────────────────

def test_discard_all_ends_the_session_and_touches_no_medicine(env, caplog):
    caplog.set_level(logging.INFO)
    env.db.meds.append({"u_id": 7, "med_name": "KEEP ME", "is_active": True})
    draft_id = _draft(env.db, RECEIPT["result"])
    at = datetime.datetime(2026, 10, 4, 3, 0, tzinfo=UTC)
    assert _discard(env.db, draft_id, at=at) == "discarded"

    assert env.db.inserts == [] and env.db.intakes == []
    assert env.db.meds == [{"u_id": 7, "med_name": "KEEP ME", "is_active": True}]
    assert env.db.drafts[draft_id]["status"] == "discarded" and env.db.drafts[draft_id]["result"] is None
    [row] = env.db.outbox
    assert row["dedupe_key"] == f"line_photo:{draft_id}:discard:{at.isoformat()}"
    assert _texts(row) == [line_photo.DISCARDED_TEXT]
    assert env.consent_reads == []   # discarding saves nothing: no consent check
    lines = [r.getMessage() for r in caplog.records if "[LINE] photo save" in r.getMessage()]
    assert lines == ["[LINE] photo save: discarded"]
    for secret in (PATIENT, TOKEN, draft_id, "VITACOBAL"):
        assert secret not in caplog.text


def test_after_a_discard_both_buttons_only_say_it_is_gone(env):
    draft_id = _draft(env.db, RECEIPT["result"])
    _discard(env.db, draft_id, at=datetime.datetime(2026, 10, 4, 3, 0, tzinfo=UTC))
    assert _press(env.db, draft_id, at=datetime.datetime(2026, 10, 4, 3, 1, tzinfo=UTC)) == "gone"
    assert _discard(env.db, draft_id, at=datetime.datetime(2026, 10, 4, 3, 2, tzinfo=UTC)) == "gone"
    assert env.db.inserts == [] and env.db.drafts[draft_id]["status"] == "discarded"
    assert [_texts(row) for row in env.db.outbox][1:] == [["這份清單已刪除。/ This list was already discarded."]] * 2


def test_after_a_save_discard_all_changes_nothing(env):
    # Saved on LINE, or confirmed on the Scan page (POST /api/line-drafts/{id}/saved): the session is over.
    draft_id = _draft(env.db, RECEIPT["result"])
    _press(env.db, draft_id, at=datetime.datetime(2026, 10, 4, 3, 0, tzinfo=UTC))
    assert _discard(env.db, draft_id, at=datetime.datetime(2026, 10, 4, 3, 1, tzinfo=UTC)) == "already"
    assert len(env.db.inserts) == 3 and len(env.db.meds) == 3
    assert env.db.drafts[draft_id]["status"] == "saved" and env.db.drafts[draft_id]["result"] is not None
    assert _texts(env.db.outbox[1]) == ["已經儲存過了。/ Already saved."]


@pytest.mark.parametrize("case", ["someone_else", "no_row", "expired"])
def test_discard_all_by_someone_else_or_too_late_changes_nothing(env, case):
    draft_id = _draft(env.db, RECEIPT["result"], hours_left=-0.01 if case == "expired" else 20)
    if case == "someone_else":
        _discard(env.db, draft_id, sender=OTHER)
        assert env.replies == [(TOKEN, OTHER, line_photo.EXPIRED_TEXT)] and env.db.outbox == []
    elif case == "no_row":
        _discard(env.db, str(uuid.uuid4()))
        assert env.replies == [(TOKEN, PATIENT, line_photo.EXPIRED_TEXT)] and env.db.outbox == []
    else:
        assert _discard(env.db, draft_id) == "expired"
        assert _texts(env.db.outbox[0]) == [line_photo.EXPIRED_TEXT]
    assert env.db.drafts[draft_id]["status"] == "pending" and env.db.drafts[draft_id]["result"] is not None


# ── Change items ─────────────────────────────────────────────────────────────

def test_change_items_sends_the_patient_to_the_app_and_changes_nothing(env, caplog):
    caplog.set_level(logging.INFO)
    draft_id = _draft(env.db, RECEIPT["result"])
    before = copy.deepcopy(env.db.drafts[draft_id])
    at = datetime.datetime(2026, 10, 4, 3, 0, tzinfo=UTC)
    assert _change(env.db, draft_id, at=at) == "change"

    assert env.db.drafts[draft_id] == before            # still pending, with its result
    assert env.db.inserts == [] and env.db.meds == [] and env.consent_reads == []
    [row] = env.db.outbox
    assert row["dedupe_key"] == f"line_photo:{draft_id}:change:{at.isoformat()}"
    assert row["payload"]["reply_token"] == TOKEN
    assert _texts(row) == [line_photo.CHANGE_TEXT]      # no app address: the words only, no link
    for words in ("打開 App", "現在檢查", "掃描頁", "來自 LINE", "Scan page"):
        assert words in line_photo.CHANGE_TEXT
    lines = [r.getMessage() for r in caplog.records if "[LINE] photo save" in r.getMessage()]
    assert lines == ["[LINE] photo save: change"]
    for secret in (PATIENT, TOKEN, draft_id):
        assert secret not in caplog.text

    # It can be pressed again, and the list can still be saved afterwards.
    assert _change(env.db, draft_id, at=at + datetime.timedelta(minutes=1)) == "change"
    assert _press(env.db, draft_id, at=at + datetime.timedelta(minutes=2)) == "saved"
    assert len(env.db.inserts) == 3


def test_change_items_adds_a_button_to_the_list_when_the_app_address_is_set(env, monkeypatch):
    monkeypatch.setattr(line_photo, "APP_LINK_URL", "http://medcare.lan:8080")
    draft_id = _draft(env.db, RECEIPT["result"])
    assert _change(env.db, draft_id) == "change"
    text, button = env.db.outbox[0]["payload"]["messages"]
    assert text == {"type": "text", "text": line_photo.CHANGE_TEXT}
    assert button["altText"] == button["template"]["text"] == line_photo.OPEN_APP_TEXT
    assert button["template"]["actions"] == [{"type": "uri", "label": line_photo.OPEN_APP_LABEL,
                                              "uri": f"http://medcare.lan:8080/scan?line={draft_id}"}]


@pytest.mark.parametrize("ended, outcome, text", [
    ("saved", "already", "已經儲存過了。/ Already saved."),
    ("discarded", "gone", "這份清單已刪除。/ This list was already discarded."),
    ("expired", "expired", "這份清單已過期，請重新傳送照片。/ This list has expired. Please send the photo again."),
])
def test_change_items_on_a_finished_session_only_says_it_is_over(env, monkeypatch, ended, outcome, text):
    monkeypatch.setattr(line_photo, "APP_LINK_URL", "http://medcare.lan:8080")
    draft_id = _draft(env.db, RECEIPT["result"], hours_left=-0.01 if ended == "expired" else 20)
    first = datetime.datetime(2026, 10, 4, 3, 0, tzinfo=UTC)
    if ended == "saved":
        _press(env.db, draft_id, at=first)
    elif ended == "discarded":
        _discard(env.db, draft_id, at=first)
    assert _change(env.db, draft_id, at=first + datetime.timedelta(minutes=1)) == outcome
    assert _texts(env.db.outbox[-1]) == [text]          # no link to a list that is over


def test_change_items_by_someone_else_gets_no_link(env, monkeypatch):
    monkeypatch.setattr(line_photo, "APP_LINK_URL", "http://medcare.lan:8080")
    draft_id = _draft(env.db, RECEIPT["result"])
    _change(env.db, draft_id, sender=OTHER)
    assert env.replies == [(TOKEN, OTHER, line_photo.EXPIRED_TEXT)] and env.db.outbox == []


@pytest.mark.parametrize("button", ["discard", "change"])
def test_a_failed_change_or_discard_does_not_say_saving_failed(env, monkeypatch, button):
    draft_id = _draft(env.db, RECEIPT["result"])

    async def broken(*args, **kwargs):
        raise RuntimeError("the database went away")

    real = line_photo._answer
    calls = []

    async def answer(conn, u_id, sender, messages, *rest):
        calls.append(messages)
        if len(calls) == 1:
            await broken()
        await real(conn, u_id, sender, messages, *rest)

    monkeypatch.setattr(line_photo, "_answer", answer)
    assert (_discard if button == "discard" else _change)(env.db, draft_id) == "failed"
    assert env.db.drafts[draft_id]["status"] == "pending" and env.db.drafts[draft_id]["result"] is not None
    assert _texts(env.db.outbox[0]) == ["現在無法處理，請再按一次。/ That didn't work. Please press the button again."]


def test_a_save_signature_does_not_discard(env):
    draft_id = _draft(env.db, RECEIPT["result"])
    forged = line_photo.sign_change(draft_id).replace(line_photo.CHANGE_ACTION, line_photo.DISCARD_ACTION)
    assert line_photo.verify_discard(forged) is None and line_photo.verify_save(forged) is None
    forged = line_photo.sign_save(draft_id).replace(line_photo.SAVE_ACTION, line_photo.DISCARD_ACTION)

    async def run():
        async with FakePool(env.db).acquire() as conn:
            return await line_photo.handle_save(conn, forged, PATIENT, TOKEN, datetime.datetime.now(UTC))

    assert asyncio.run(run()) is None
    assert env.db.drafts[draft_id]["status"] == "pending" and env.db.outbox == []


def test_a_tampered_or_foreign_postback_is_not_a_save(env):
    draft_id = _draft(env.db, RECEIPT["result"])

    async def run(data):
        async with FakePool(env.db).acquire() as conn:
            return await line_photo.handle_save(conn, data, PATIENT, TOKEN, datetime.datetime.now(UTC))

    tampered = line_photo.sign_save(draft_id)[:-1] + ("0" if line_photo.sign_save(draft_id)[-1] != "0" else "1")
    assert asyncio.run(run(tampered)) is None
    assert asyncio.run(run("action=dose_confirm&id=5&a=taken&c=3&s=abc")) is None
    assert env.db.inserts == [] and env.db.outbox == [] and env.replies == []


# ── one patient's presses, one after another (fix round 1, A) ────────────────

def test_a_press_takes_the_patients_lock_then_locks_the_medicines(env):
    env.db.meds.append(_active(RENEWAL))
    draft_id = _draft(env.db, _renewal_bag())
    at = datetime.datetime(2026, 10, 4, 3, 0, tzinfo=UTC)
    for press, minute in ((_renew, 0), (_press, 1)):
        env.db.log.clear()
        press(env.db, draft_id, at=at + datetime.timedelta(minutes=minute))
        assert env.db.log[:3] == [("draft FOR UPDATE",), ("press lock", line_photo.PRESS_LOCK, 7),
                                  ("medicines FOR UPDATE",)]
        assert env.db.log.count(("medicines FOR UPDATE",)) == 1
    # Change items and Discard all take neither.
    other = _draft(env.db, _renewal_bag())
    for press in (_change, _discard):
        env.db.log.clear()
        press(env.db, other)
        assert env.db.log in ([("draft FOR UPDATE",)], [("draft FOR UPDATE",), ("update draft",)])


def test_two_photos_of_one_bag_saved_at_the_same_moment_save_once(env):
    first, second = _draft(env.db, _result(_med("GOOD"))), _draft(env.db, _result(_med("GOOD")))

    async def both():
        async def press(draft_id, second_of_minute):
            async with FakePool(env.db).acquire() as conn:
                return await line_photo.handle_save(
                    conn, line_photo.sign_save(draft_id), PATIENT, TOKEN,
                    datetime.datetime(2026, 10, 4, 3, 0, second_of_minute, tzinfo=UTC))
        return await asyncio.gather(press(first, 0), press(second, 1))

    # The second press waits for the first, then finds GOOD saved from the same bag.
    assert asyncio.run(both()) == ["saved", "saved"]
    assert [args[1] for args in env.db.inserts] == ["GOOD"]
    assert sorted(_texts(row)[0] for row in env.db.outbox) == [
        "已儲存 1 種藥。/ Saved 1 medicine.", "沒有新的藥需要儲存。/ Nothing new to save.\nGOOD（已在清單中 / already saved）"]


def test_two_renew_presses_on_one_list_at_the_same_moment_renew_once(env):
    env.db.meds.append(_active(RENEWAL))
    draft_id = _draft(env.db, _result(_med(RENEWAL)))
    data = line_photo.sign_renew(draft_id)

    async def both():
        async def press(second_of_minute):
            async with FakePool(env.db).acquire() as conn:
                return await line_photo.handle_save(
                    conn, data, PATIENT, TOKEN, datetime.datetime(2026, 10, 4, 3, 0, second_of_minute, tzinfo=UTC))
        return await asyncio.gather(press(0), press(1))

    assert sorted(asyncio.run(both())) == ["already", "renewed"]
    assert env.db.med(5)["pills_remaining"] == Decimal("21") and len(env.db.supply) == 1


# ── a waiting line always has its button (fix round 1, B) ────────────────────

def test_a_new_medicine_saved_meanwhile_from_an_older_bag_gets_a_renew_button(env):
    # Last month's bag and this month's bag of XMED, both read first; Save all on the older list comes first.
    older = _draft(env.db, _result(_med("XMED", days=10), dispensed="2026-10-01"))
    newer = _draft(env.db, _result(_med("XMED")))
    at = datetime.datetime(2026, 10, 4, 3, 0, tzinfo=UTC)
    assert _press(env.db, older, at=at) == "saved"
    assert _press(env.db, newer, at=at + datetime.timedelta(minutes=1)) == "partial"
    row = env.db.outbox[1]
    assert _texts(row) == ["沒有新的藥需要儲存。/ Nothing new to save.\nXMED（等您按「續藥」/ waits for Renew）",
                           "我讀到 1 種藥：/ I read 1 medicine:\n1. XMED：續藥，加 15 顆，吃到 10/15\n"
                           + line_photo.FOOTER_TEXT]
    assert _labels(row) == [line_photo.RENEW_LABEL, line_photo.CHANGE_LABEL, line_photo.DISCARD_LABEL]
    assert len(row["payload"]["messages"]) == 3          # within LINE's five messages a reply
    # Its Renew button renews it, after the older bag's course (11-15 Oct).
    assert _renew(env.db, newer, at=at + datetime.timedelta(minutes=2)) == "renewed"
    assert env.db.med(101)["pills_remaining"] == Decimal("30") and env.db.med(101)["use_before"] == "2026-10-15"


def test_a_renewal_archived_meanwhile_gets_a_save_all_button(env):
    env.db.meds.append(_active(RENEWAL))
    draft_id = _draft(env.db, _result(_med(RENEWAL)))   # its list had only Renew
    env.db.med(5)["is_active"] = False                   # archived in the app before the press
    assert _renew(env.db, draft_id) == "partial"
    row = env.db.outbox[0]
    assert _texts(row)[0] == "沒有可以續藥的藥。/ Nothing to renew.\nVITACOBAL CAPSULES 0（等您按「全部儲存」/ waits for Save all）"
    assert _texts(row)[1].split("\n")[1] == "1. VITACOBAL CAPSULES 0：1錠，一天 3 次（早上、中午、晚上），5 天"
    assert _labels(row) == [line_photo.SAVE_LABEL, line_photo.CHANGE_LABEL, line_photo.DISCARD_LABEL]
    assert env.db.med(5)["pills_remaining"] == Decimal("6.00") and env.db.supply == []


def test_the_fresh_list_is_read_after_the_press_writes(env):
    env.db.meds.append(_active(RENEWAL))
    draft_id = _draft(env.db, _renewal_bag())
    env.db.log.clear()
    assert _renew(env.db, draft_id) == "partial"
    reads = [index for index, entry in enumerate(env.db.log) if entry == ("medicines",)]
    writes = [index for index, entry in enumerate(env.db.log)
              if entry[0] in ("update medication", "supply", "update draft")]
    assert len(reads) == 1 and writes and reads[0] > max(writes)


# ── kinds and blocks at the press (fix round 1, C) ───────────────────────────

def _check_first(env):
    """A medicine whose dose times changed, and one added by hand (a name, no dispensing date)."""
    env.db.meds += [_active("CHANGED", schedule_time=json.dumps({"morning": True})),
                    {"u_id": 7, "med_id": 6, "med_name": "BYHAND", "is_active": True}]
    return _draft(env.db, _result(_med("CHANGED"), _med("BYHAND")))


def test_a_check_first_line_is_never_saved_or_renewed_at_a_press(env):
    draft_id = _check_first(env)
    at = datetime.datetime(2026, 10, 4, 3, 0, tzinfo=UTC)
    assert _renew(env.db, draft_id, at=at) == "partial"
    assert _press(env.db, draft_id, at=at + datetime.timedelta(minutes=1)) == "partial"
    assert env.db.inserts == [] and env.db.supply == [] and env.db.med(5)["pills_remaining"] == Decimal("6.00")
    left = ("CHANGED（請在 App 檢查 / check in the app）\nBYHAND（請在 App 檢查 / check in the app）\n"
            "還有 2 種藥等您在 App 的掃描頁檢查。/ 2 more to check on the Scan page in the app.")
    # Everything left needs the app: the answer alone, no list.
    assert [row["payload"]["messages"] for row in env.db.outbox] == [
        [{"type": "text", "text": "沒有可以續藥的藥。/ Nothing to renew.\n" + left}],
        [{"type": "text", "text": "沒有新的藥需要儲存。/ Nothing new to save.\n" + left}]]
    assert _kept(env, draft_id) == ["CHANGED", "BYHAND"]


@pytest.mark.parametrize("block, line, medicine, reason", [
    ("expired", _med(RENEWAL, med_use_before="2026-10-01"), {}, "（藥品已過期 / past its date）"),
    ("ended", _med(RENEWAL, days=1, stock=3), {
        "use_before": "2026-09-20",
        "prescription_meta": json.dumps({"date_dispensed": "2026-09-10", "days": 6, "course_end": "2026-09-20"})},
     "（療程已結束 / course ended）"),
])
def test_a_blocked_renewal_is_not_renewed(env, block, line, medicine, reason):
    env.db.meds.append(_active(RENEWAL, **medicine))
    result = _result(line)
    draft_id = _draft(env.db, result)
    row = {"id": 5, "name": RENEWAL, **{key: env.db.med(5)[key] for key in SELECTED[2:]}}
    [draft] = line_photo._sorted_drafts(result, "2026-10-04", [row])
    assert (draft["kind"], draft["block"]) == ("renew", block)   # a renewal, blocked
    assert _renew(env.db, draft_id) == "partial"     # signed by hand: its list has no Renew button
    assert env.db.med(5)["pills_remaining"] == Decimal("6.00") and env.db.supply == []
    assert _texts(env.db.outbox[0]) == [
        "沒有可以續藥的藥。/ Nothing to renew.\n" + RENEWAL + reason
        + "\n還有 1 種藥等您在 App 的掃描頁檢查。/ 1 more to check on the Scan page in the app."]
    assert _kept(env, draft_id) == [RENEWAL]


def test_only_the_plain_renewal_of_four_is_renewed(env):
    env.db.meds += [_active("PLAIN"), _active("EXPIRING", med_id=6),
                    _active("ENDING", med_id=7, use_before="2026-09-20", prescription_meta=json.dumps(
                        {"date_dispensed": "2026-09-10", "days": 6, "course_end": "2026-09-20"})),
                    _active("CHANGED", med_id=8, schedule_time=json.dumps({"morning": True}))]
    draft_id = _draft(env.db, _result(_med("PLAIN"), _med("EXPIRING", med_use_before="2026-10-01"),
                                      _med("ENDING", days=1, stock=3), _med("CHANGED")))
    assert _renew(env.db, draft_id) == "partial"
    assert [env.db.med(med_id)["pills_remaining"] for med_id in (5, 6, 7, 8)] == [
        Decimal("21"), Decimal("6.00"), Decimal("6.00"), Decimal("6.00")]
    assert [row["med_id"] for row in env.db.supply] == [5]
    assert _texts(env.db.outbox[0]) == [
        "已續藥 1 種。/ Renewed 1 medicine.\nEXPIRING（藥品已過期 / past its date）\n"
        "ENDING（療程已結束 / course ended）\nCHANGED（請在 App 檢查 / check in the app）\n"
        "還有 3 種藥等您在 App 的掃描頁檢查。/ 3 more to check on the Scan page in the app."]
    assert _kept(env, draft_id) == ["EXPIRING", "ENDING", "CHANGED"]


def test_a_database_failure_in_the_middle_of_a_renew_press_rolls_everything_back(env, caplog):
    caplog.set_level(logging.INFO)
    env.db.meds += [_active(RENEWAL), _active("B12 TABLETS", med_id=6)]
    env.db.fail_supply_for = 6   # B12's refill record fails, after VITACOBAL was renewed and B12's pills changed
    draft_id = _draft(env.db, _result(_med(RENEWAL), _med("B12 TABLETS")))
    stored = copy.deepcopy(env.db.drafts[draft_id])
    at = datetime.datetime(2026, 10, 4, 3, 0, tzinfo=UTC)
    assert _renew(env.db, draft_id, at=at) == "failed"
    assert ("supply", 5) in env.db.log and ("update medication", 6) in env.db.log   # it failed half-way
    for med_id in (5, 6):
        assert (env.db.med(med_id)["pills_remaining"], env.db.med(med_id)["use_before"]) == (
            Decimal("6.00"), "2026-10-07")
    assert env.db.supply == [] and env.db.drafts[draft_id] == stored
    [row] = env.db.outbox
    assert row["dedupe_key"] == f"line_photo:{draft_id}:renew:{at.isoformat()}"
    assert _texts(row) == [line_photo.SAVE_FAILED_TEXT]
    assert "the database went away" not in caplog.text


def test_renew_never_changes_how_a_medicine_is_taken(env, monkeypatch):
    env.db.meds.append(_active(RENEWAL))
    calls = []
    real = line_photo.renew_medication

    async def spy(conn, u_id, med_id, payload, **kwargs):
        calls.append(kwargs)
        return await real(conn, u_id, med_id, payload, **kwargs)

    monkeypatch.setattr(line_photo, "renew_medication", spy)
    assert _renew(env.db, _draft(env.db, _result(_med(RENEWAL)))) == "renewed"
    assert calls == [{"apply_way": False}]


# ── the webhook ──────────────────────────────────────────────────────────────

SECRET = "channel-secret"


def _webhook(events):
    body = json.dumps({"events": events}).encode()
    signature = base64.b64encode(hmac.new(SECRET.encode(), body, hashlib.sha256).digest()).decode()

    async def receive():
        return {"type": "http.request", "body": body, "more_body": False}

    request = Request({"type": "http", "headers": [(b"x-line-signature", signature.encode())]}, receive)
    return asyncio.run(api_notify.line_webhook(request))


def _postback(data, user_id=PATIENT):
    return {"type": "postback", "postback": {"data": data}, "source": {"type": "user", "userId": user_id},
            "replyToken": TOKEN}


def test_dose_confirm_postbacks_still_reach_their_handler(env, monkeypatch):
    monkeypatch.setattr(api_notify, "LINE_CHANNEL_SECRET", SECRET)
    monkeypatch.setattr(api_notify, "get_pool", lambda: FakePool(env.db))
    handled = []

    async def handle_postback(conn, data, sender, reply_token, received_at=None):
        handled.append((data, sender, reply_token))
        return {"status": "taken"}

    monkeypatch.setattr(dose_confirmation, "handle_postback", handle_postback)
    dose_data = "action=dose_confirm&id=5&a=taken&c=3&s=0123456789abcdef"
    draft_id = _draft(env.db, RECEIPT["result"])

    _webhook([_postback(dose_data, OTHER), _postback(line_photo.sign_save(draft_id))])

    assert handled == [(dose_data, OTHER, TOKEN)]          # the dose answer reached its handler, the save did not
    assert len(env.db.inserts) == 3 and env.db.drafts[draft_id]["status"] == "saved"
