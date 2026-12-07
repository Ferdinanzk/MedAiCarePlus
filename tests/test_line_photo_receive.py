"""Task 3 of docs/superpowers/plans/2026-11-08-line-medicine-photo.md: a photo sent to the LINE account is checked
(who sent it, consent, the hourly limit), read in the background and answered with the list and a Save all button."""

import asyncio
import base64
import copy
import datetime
import hashlib
import hmac
import json
import logging
import sys
import threading
import time
import types
import uuid
from decimal import Decimal

import pytest
from starlette.requests import Request

_asyncpg_stub = types.ModuleType("asyncpg")
_asyncpg_stub.Pool = object
sys.modules.setdefault("asyncpg", _asyncpg_stub)

from app.routers import api_notify  # noqa: E402
from app.services import dose_confirmation, line_photo, outbox_dispatcher  # noqa: E402
from app.services.ocr_service import OCRServiceError  # noqa: E402

UTC = datetime.timezone.utc
TODAY = datetime.date(2026, 10, 4)
PATIENT = "U-patient-4711"
TOKEN = "RT-token-0815"
MESSAGE = "MSG-90210"
MAIN_THREAD = threading.get_ident()
EVERY_MEAL = {"morning": True, "noon": True, "night": True, "bedtime": False, "before_meals": False,
              "after_meals": True}
# What `_active_medicines` selects: the medicine row's keys of scan_rules.active_medicine_of.
SELECTED = ("med_id AS id", "med_name AS name", "dosage", "dose_form", "units_per_dose", "schedule_time",
            "use_before", "pills_remaining", "prescription_meta", "min_interval_minutes", "max_daily_doses")


def _active(name, **changes):
    """A medicine the patient has, as the medication table holds it (JSONB as text, NUMERIC as Decimal): 6 left,
    a course from a bag dispensed 26 Sep that ends 7 Oct, taken as `_med` says."""
    med = {"u_id": 7, "med_id": 5, "med_name": name, "dosage": "500mg", "dose_form": "solid_oral",
           "units_per_dose": Decimal("1.00"), "schedule_time": json.dumps(EVERY_MEAL), "use_before": "2026-10-07",
           "pills_remaining": Decimal("6.00"), "is_active": True, "min_interval_minutes": None,
           "max_daily_doses": None,
           "prescription_meta": json.dumps({"date_dispensed": "2026-09-26", "days": 6, "course_end": "2026-10-07"})}
    med.update(changes)
    return med


def _selected(med):
    """The row `_active_medicines` gets for a medicine (a name alone stands for a medicine added by hand)."""
    return {"id": med.get("med_id", 1), "name": med["med_name"], "dosage": med.get("dosage"),
            "dose_form": med.get("dose_form"), "units_per_dose": med.get("units_per_dose", Decimal("1.00")),
            "schedule_time": med.get("schedule_time"), "use_before": med.get("use_before"),
            "pills_remaining": med.get("pills_remaining", Decimal("0.00")),
            "prescription_meta": med.get("prescription_meta"),
            "min_interval_minutes": med.get("min_interval_minutes"), "max_daily_doses": med.get("max_daily_doses")}


# ── fakes ────────────────────────────────────────────────────────────────────

class FakeDB:
    def __init__(self):
        self.users = [{"u_id": 7, "line_id": PATIENT, "user_active": True}]
        self.contacts = []
        self.drafts = {}
        self.meds = []
        self.outbox = []
        self.consent = {7: True}
        self.transactions = 0

    async def fetch(self, query, *args):
        if "UPDATE line_photo_draft" in query:   # the start-up sweep of reads a restart cut off
            assert "status = 'reading'" in query and "created_at < NOW() - make_interval(mins => $1)" in query
            assert "SET status = 'failed', error_code = 'interrupted'" in query and "RETURNING" in query
            assert self.transactions, "the sweep runs in a transaction"
            since = datetime.datetime.now(UTC) - datetime.timedelta(minutes=args[0])
            rows = []
            for draft in self.drafts.values():
                if draft["status"] == "reading" and draft["created_at"] < since:
                    draft.update(status="failed", error_code="interrupted")
                    line_id = next(u["line_id"] for u in self.users if u["u_id"] == draft["u_id"])
                    rows.append({"draft_id": uuid.UUID(draft["draft_id"]), "u_id": draft["u_id"], "line_id": line_id})
            return rows
        if 'FROM "user"' in query:
            assert "line_id = $1" in query and "user_active = TRUE" in query
            return [{"u_id": u["u_id"]} for u in self.users if u["line_id"] == args[0] and u["user_active"]]
        if "FROM medication" in query:
            assert "u_id = $1" in query and "is_active IS NOT FALSE" in query
            assert "FOR UPDATE" not in query   # the list at reading time locks nothing
            for column in SELECTED:
                assert column in query, column
            return [_selected(m) for m in self.meds if m["u_id"] == args[0] and m.get("is_active") is not False]
        raise AssertionError(query)

    async def fetchval(self, query, *args):
        if "FROM family_contacts" in query:
            assert "relationship IS DISTINCT FROM 'user'" in query
            return 1 if any(c["line_id"] == args[0] and c["relationship"] != "user" for c in self.contacts) else None
        if "INSERT INTO line_photo_draft" in query:
            assert "ON CONFLICT (line_message_id) DO NOTHING" in query
            assert "NOW() + make_interval(hours => $4)" in query
            draft_id, u_id, message_id, hours = args
            assert hours == line_photo.LINE_PHOTO_SESSION_HOURS == 24
            if any(d["line_message_id"] == message_id for d in self.drafts.values()):
                return None
            self.drafts[draft_id] = {"draft_id": draft_id, "u_id": u_id, "line_message_id": message_id,
                                     "status": "reading", "result": None, "error_code": None,
                                     "created_at": datetime.datetime.now(UTC)}
            return draft_id
        if "FROM line_photo_draft" in query:
            assert "created_at > NOW() - INTERVAL '1 hour'" in query
            since = datetime.datetime.now(UTC) - datetime.timedelta(hours=1)
            return sum(1 for d in self.drafts.values() if d["u_id"] == args[0] and d["created_at"] > since)
        if "INSERT INTO notification_outbox" in query:
            dedupe_key, u_id, contact_id, line_id, kind, priority, payload = args
            if any(r["dedupe_key"] == dedupe_key for r in self.outbox):
                return None
            self.outbox.append({"dedupe_key": dedupe_key, "u_id": u_id, "recipient_contact_id": contact_id,
                                "recipient_line_id": line_id, "kind": kind, "priority": priority,
                                "payload": json.loads(payload)})
            return len(self.outbox)
        raise AssertionError(query)

    async def execute(self, query, *args):
        assert "UPDATE line_photo_draft" in query and "WHERE draft_id = $1" in query, query
        draft = self.drafts[args[0]]
        if "result = $2::jsonb" in query:
            draft.update(status="pending", result=json.loads(args[1]))
        else:
            draft.update(status=args[1], error_code=args[2])

    def transaction(self):
        db = self

        class Transaction:   # rolled back on an exception, as PostgreSQL does
            async def __aenter__(self):
                db.transactions += 1
                self.saved = copy.deepcopy((db.drafts, db.outbox))

            async def __aexit__(self, exc_type, *exc):
                if exc_type is not None:
                    db.drafts, db.outbox = self.saved
                return False

        return Transaction()


class FakePool:
    def __init__(self, db):
        self.db = db

    def acquire(self):
        db = self.db

        class Acquire:
            async def __aenter__(self):
                return db

            async def __aexit__(self, *exc):
                return False

        return Acquire()


class FakeOCR:
    gemini_api_key = "key"

    def __init__(self, result=None, error=None, delay=0.0):
        self.result, self.error, self.delay = result, error, delay
        self.calls = []

    def process_image(self, image_bytes):
        self.calls.append((image_bytes, threading.get_ident()))
        if self.delay:
            time.sleep(self.delay)
        if self.error:
            raise self.error
        return self.result


@pytest.fixture
def env(monkeypatch):
    db = FakeDB()
    calls = []
    spawned = []
    wakes = []
    content = {"answer": ("ok", b"jpeg-bytes")}

    def reply_text(token, to, text):
        calls.append(("reply_text", token, to, text, threading.get_ident()))
        return {"sent": True}

    def start_loading(chat_id, seconds=60):
        calls.append(("start_loading", chat_id, seconds, threading.get_ident()))
        return True

    def get_content(message_id, max_bytes):
        calls.append(("get_content", message_id, max_bytes, threading.get_ident()))
        return content["answer"]

    service = types.SimpleNamespace(reply_text=reply_text, start_loading=start_loading, get_content=get_content)

    async def get_state(u_id):
        return {"core": {"granted": db.consent.get(u_id, False), "terms_version": line_photo.consent_service.config
                         .TERMS_VERSION}}

    monkeypatch.setattr(line_photo, "get_pool", lambda: FakePool(db))
    monkeypatch.setattr(line_photo.LineService, "get_instance", classmethod(lambda cls: service))
    monkeypatch.setattr(line_photo.consent_service, "get_state", get_state)
    monkeypatch.setattr(line_photo, "_spawn", spawned.append)
    monkeypatch.setattr(line_photo.outbox, "wake", lambda: wakes.append(1))
    monkeypatch.setattr(line_photo.memory, "local_today", lambda: TODAY)
    ns = types.SimpleNamespace(db=db, calls=calls, spawned=spawned, wakes=wakes, content=content,
                               ocr=FakeOCR(result=_result(_med("PANADOL"))))
    monkeypatch.setattr(line_photo.OCRService, "get_instance", classmethod(lambda cls: ns.ocr))
    yield ns
    for coro in spawned:
        coro.close()


def _image(message_id=MESSAGE, source="user", provider="line", user=PATIENT):
    source_info = {"type": source, "userId": user}
    if source == "group":
        source_info["groupId"] = "G1"
    if source == "room":
        source_info["roomId"] = "R1"
    return {"type": "message", "message": {"type": "image", "id": message_id, "contentProvider": {"type": provider}},
            "source": source_info, "replyToken": TOKEN}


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


def _result(*meds, **paper):
    result = {key: meds[0].get(key, "N/A") for key in ("med_name", "dosage", "quantity", "amount_each_intake")}
    result.update({"hospital": "N/A", "prescription_no": "N/A", "use_before": "N/A", "physician": "N/A",
                   "pharmacist": "N/A", "patient_name": "N/A", "date_dispensed": "N/A", "pharmacy": "N/A",
                   "visit_date": "N/A", "document_type": "medicine_bag", "medications": list(meds)})
    result.update(paper)
    return result


def _receive(event, received_at=None):
    return asyncio.run(line_photo.receive(event, received_at or datetime.datetime.now(UTC)))


def _read(env, received_at=None, event=None):
    """A photo through receive, then its background task run to the end."""
    received_at = received_at or datetime.datetime.now(UTC)
    assert _receive(event or _image(), received_at) == "reading"
    assert len(env.spawned) == 1
    return asyncio.run(env.spawned.pop())


def _only_draft(env):
    assert len(env.db.drafts) == 1
    return next(iter(env.db.drafts.values()))


def _texts(row):
    return [m["text"] for m in row["payload"]["messages"] if m["type"] == "text"]


# ── who sent it ──────────────────────────────────────────────────────────────

@pytest.mark.parametrize("source", ["group", "room"])
def test_group_and_room_photos_are_ignored(env, monkeypatch, source):
    def no_db():
        raise AssertionError("a group photo must not reach the database")

    monkeypatch.setattr(line_photo, "get_pool", no_db)
    assert _receive(_image(source=source)) == "ignored"
    assert env.calls == [] and env.spawned == [] and env.wakes == []


def test_unlinked_sender_is_told_to_link(env):
    env.db.contacts.append({"line_id": "U-stranger", "relationship": "user"})   # a patient row's own contact only
    assert _receive(_image(user="U-stranger")) == "not_linked"
    (call,) = env.calls
    assert call[:4] == ("reply_text", TOKEN, "U-stranger", line_photo.NOT_LINKED_TEXT)
    assert call[4] != MAIN_THREAD
    assert env.db.drafts == {} and env.db.outbox == [] and env.spawned == []


def test_shared_line_id_outcome(env, caplog):
    # Two active accounts on one LINE id: the same answer as an unlinked sender, but its own outcome in the log.
    caplog.set_level(logging.INFO)
    env.db.users.append({"u_id": 8, "line_id": PATIENT, "user_active": True})
    assert _receive(_image()) == "shared_line_id"
    assert [c[3] for c in env.calls] == [line_photo.NOT_LINKED_TEXT]
    assert env.db.drafts == {} and env.spawned == []
    lines = [r.getMessage() for r in caplog.records if r.getMessage().startswith("[LINE] photo")]
    assert lines == ["[LINE] photo: shared_line_id"]
    assert PATIENT not in caplog.text


def test_an_inactive_second_account_does_not_hide_the_patient(env):
    env.db.users.append({"u_id": 8, "line_id": PATIENT, "user_active": False})
    assert _receive(_image()) == "reading"
    assert _only_draft(env)["u_id"] == 7


def test_family_sender_is_refused(env):
    env.db.contacts.append({"line_id": "U-family", "relationship": "child"})
    assert _receive(_image(user="U-family")) == "family"
    assert [c[:4] for c in env.calls] == [("reply_text", TOKEN, "U-family", line_photo.FAMILY_TEXT)]
    assert env.db.drafts == {} and env.db.outbox == [] and env.spawned == []


def test_patient_without_current_consent_is_refused_without_download(env):
    env.db.consent[7] = False
    received = datetime.datetime.now(UTC)
    assert _receive(_image(), received) == "consent"
    (row,) = env.db.outbox
    assert row["dedupe_key"] == f"line_photo:msg:{MESSAGE}:consent"
    assert (row["kind"], row["priority"], row["u_id"], row["recipient_line_id"]) == ("line_photo", 1, 7, PATIENT)
    assert _texts(row) == [line_photo.CONSENT_TEXT]
    assert row["payload"]["reply_token"] == TOKEN
    assert row["payload"]["reply_until"] == (received + datetime.timedelta(seconds=50)).isoformat()
    assert env.wakes == [1]
    assert env.calls == [] and env.db.drafts == {} and env.spawned == []


# ── one row per photo, the hourly limit ──────────────────────────────────────

def test_redelivered_photo_is_read_once(env):
    assert _receive(_image()) == "reading"
    assert _receive(_image()) == "duplicate"
    assert len(env.db.drafts) == 1 and len(env.spawned) == 1
    assert env.db.outbox == [] and env.calls == []


def test_eleventh_photo_in_an_hour_is_refused(env):
    for n in range(10):
        assert _receive(_image(message_id=f"m{n}")) == "reading"
    assert _receive(_image(message_id="m10")) == "too_many"
    refused = next(d for d in env.db.drafts.values() if d["line_message_id"] == "m10")
    assert (refused["status"], refused["error_code"]) == ("refused", "too_many")
    (row,) = env.db.outbox
    assert row["dedupe_key"] == f"line_photo:{refused['draft_id']}:too_many"
    assert _texts(row) == [line_photo.TOO_MANY_TEXT] and row["payload"]["reply_token"] == TOKEN
    assert len(env.spawned) == 10

    # An hour later the ten photos no longer count; the refused one still does.
    for draft in env.db.drafts.values():
        if draft["status"] == "reading":
            draft["created_at"] -= datetime.timedelta(hours=2)
    for n in range(9):
        assert _receive(_image(message_id=f"later{n}")) == "reading"
    assert _receive(_image(message_id="later9")) == "too_many"


def test_external_photo_is_not_downloaded(env):
    assert _receive(_image(provider="external")) == "external"
    draft = _only_draft(env)
    assert (draft["status"], draft["error_code"]) == ("failed", "external")
    (row,) = env.db.outbox
    assert row["dedupe_key"] == f"line_photo:{draft['draft_id']}:external"
    assert _texts(row) == [line_photo.UNREADABLE_TEXT]
    assert env.calls == [] and env.spawned == []


# ── reading it ───────────────────────────────────────────────────────────────

def _failed_with(env, outcome, code, text):
    draft = _only_draft(env)
    assert (draft["status"], draft["error_code"], draft["result"]) == ("failed", code, None)
    (row,) = env.db.outbox
    assert row["dedupe_key"] == f"line_photo:{draft['draft_id']}:{outcome}"
    assert (row["kind"], row["priority"], row["recipient_line_id"]) == ("line_photo", 1, PATIENT)
    assert _texts(row) == [text] and row["payload"]["reply_token"] == TOKEN
    assert env.wakes == [1]


def test_too_big_photo(env):
    env.content["answer"] = ("too_large", None)
    assert _read(env) == "too_large"
    _failed_with(env, "too_large", "too_large", line_photo.TOO_BIG_TEXT)
    assert env.ocr.calls == []
    assert [c[:3] for c in env.calls if c[0] == "get_content"] == [("get_content", MESSAGE, 10 * 1024 * 1024)]


def test_download_failure_is_busy(env):
    env.content["answer"] = ("failed", None)
    assert _read(env) == "download_failed"
    _failed_with(env, "download_failed", "download_failed", line_photo.BUSY_TEXT)
    assert env.ocr.calls == []


@pytest.mark.parametrize("code", ["invalid_image", "ocr_no_prescription_text", "ocr_incomplete_schedule"])
def test_unreadable_photo_codes(env, code):
    env.ocr = FakeOCR(error=OCRServiceError(code, "message", 422))
    assert _read(env) == "unreadable"
    _failed_with(env, "unreadable", code, line_photo.UNREADABLE_TEXT)


@pytest.mark.parametrize("error, code", [
    (OCRServiceError("ocr_provider_busy", "busy", 503), "ocr_provider_busy"),
    (OCRServiceError("ocr_unavailable", "off", 503), "ocr_unavailable"),
    (OCRServiceError("ocr_provider_timeout", "late", 504), "ocr_provider_timeout"),
    (RuntimeError("boom"), "ocr_error"),
    (None, "ocr_timeout"),
])
def test_reader_errors_and_timeout_are_busy(env, monkeypatch, error, code):
    if error is None:
        monkeypatch.setattr("app.services.ocr_service.OCR_GEMINI_IMAGE_BUDGET", 0.05)
        env.ocr = FakeOCR(result=_result(_med("PANADOL")), delay=0.3)
    else:
        env.ocr = FakeOCR(error=error)
    assert _read(env) == "busy"
    _failed_with(env, "busy", code, line_photo.BUSY_TEXT)


def test_unexpected_error_still_answers_busy(env, monkeypatch, caplog):
    # Anything that goes wrong after the download (an unexpected OCR value here) still answers the patient.
    caplog.set_level(logging.DEBUG)

    def broken(*args):
        raise ValueError("SECRETMEDNAME")

    monkeypatch.setattr(line_photo, "list_messages", broken)
    assert _read(env) == "error"
    _failed_with(env, "error", "error", line_photo.BUSY_TEXT)
    lines = [r.getMessage() for r in caplog.records if r.getMessage().startswith("[LINE] photo")]
    assert lines == ["[LINE] photo: error (ValueError)"]
    assert "SECRETMEDNAME" not in caplog.text and PATIENT not in caplog.text and TOKEN not in caplog.text


def test_a_second_failure_while_answering_is_only_logged(env, monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)

    async def no_outbox(*args, **kwargs):
        raise ConnectionError(f"{PATIENT} {TOKEN}")

    monkeypatch.setattr(line_photo, "_answer", no_outbox)
    assert _read(env) == "error"
    assert env.db.outbox == [] and env.wakes == []
    lines = [r.getMessage() for r in caplog.records if r.getMessage().startswith("[LINE] photo")]
    assert lines == ["[LINE] photo: error (ConnectionError), not answered (ConnectionError)"]
    assert PATIENT not in caplog.text and TOKEN not in caplog.text


def test_good_read_stores_the_result_and_answers_with_the_list_and_button(env):
    result = _result(_med("PANADOL"), _med("IBU", amount_each_intake="N/A", units_per_dose=2.0, as_needed=True,
                                           days=None, times_per_day=None, max_per_day=4,
                                           schedule_time={s: False for s in line_photo.scan_rules.SLOTS}))
    env.ocr = FakeOCR(result=result)
    env.db.meds.append({"u_id": 7, "med_name": "IBU", "is_active": False})   # stopped: not a duplicate
    env.db.meds.append({"u_id": 8, "med_name": "PANADOL"})                    # another patient's
    received = datetime.datetime.now(UTC)
    assert _read(env, received) == "read"

    draft = _only_draft(env)
    assert (draft["status"], draft["result"]) == ("pending", result)
    assert env.ocr.calls[0][0] == b"jpeg-bytes"
    (row,) = env.db.outbox
    assert row["dedupe_key"] == f"line_photo:{draft['draft_id']}:read"
    assert (row["kind"], row["priority"], row["u_id"], row["recipient_line_id"], row["recipient_contact_id"]) == \
        ("line_photo", 1, 7, PATIENT, None)
    assert row["payload"]["reply_token"] == TOKEN
    assert row["payload"]["reply_until"] == (received + datetime.timedelta(seconds=50)).isoformat()
    text, template = row["payload"]["messages"]
    assert text == {"type": "text", "text":
                    "我讀到 2 種藥：/ I read 2 medicines:\n"
                    "1. PANADOL：1錠，一天 3 次（早上、中午、晚上），5 天\n"
                    "2. IBU：每次 2，需要時服用\n"
                    + line_photo.FOOTER_TEXT + "\n"
                    "這份清單保留 24 小時。/ This list stays open for 24 hours."}
    assert template["type"] == "template" and template["altText"] == line_photo.BUTTON_TEXT
    assert template["template"]["type"] == "buttons" and template["template"]["text"] == line_photo.BUTTON_TEXT
    action, change, discard = template["template"]["actions"]
    assert change == {"type": "postback", "label": line_photo.CHANGE_LABEL, "displayText": line_photo.CHANGE_LABEL,
                      "data": line_photo.sign_change(draft["draft_id"])}
    assert line_photo.verify_change(change["data"]) == draft["draft_id"]
    assert line_photo.verify_save(change["data"]) is None and line_photo.verify_discard(change["data"]) is None
    assert line_photo.verify_change(action["data"]) is None and line_photo.verify_change(discard["data"]) is None
    assert action == {"type": "postback", "label": line_photo.SAVE_LABEL, "displayText": line_photo.SAVE_LABEL,
                      "data": line_photo.sign_save(draft["draft_id"])}
    assert line_photo.verify_save(action["data"]) == draft["draft_id"]
    assert discard == {"type": "postback", "label": line_photo.DISCARD_LABEL,
                       "displayText": line_photo.DISCARD_LABEL, "data": line_photo.sign_discard(draft["draft_id"])}
    assert line_photo.verify_discard(discard["data"]) == draft["draft_id"]
    assert line_photo.verify_save(discard["data"]) is None and line_photo.verify_discard(action["data"]) is None
    assert env.wakes == [1]
    # Every LINE call and the reader ran off the event loop; the loading animation came first.
    assert [c[0] for c in env.calls] == ["start_loading", "get_content"]
    assert env.calls[0][1:3] == (PATIENT, 60)
    assert all(c[-1] != MAIN_THREAD for c in env.calls) and env.ocr.calls[0][1] != MAIN_THREAD


def test_late_read_goes_by_push(env):
    received = datetime.datetime.now(UTC) - datetime.timedelta(minutes=3)
    assert _read(env, received) == "read"
    (row,) = env.db.outbox
    assert row["payload"]["reply_until"] == (received + datetime.timedelta(seconds=50)).isoformat()
    assert not outbox_dispatcher._reply_is_fresh(row["payload"], datetime.datetime.now(UTC))


def test_duplicates_and_problems_are_marked_in_the_list(env):
    env.ocr = FakeOCR(result=_result(_med("Panadol"), _med("NO STOCK", stock=0), _med("GOOD"),
                                     date_dispensed="2026-10-03"))
    # The same bag as the medicine the patient already has: both dispensed on 3 Oct.
    env.db.meds.append(_active("PANA DOL", prescription_meta=json.dumps({"date_dispensed": "2026-10-03"})))
    assert _read(env) == "read"
    (row,) = env.db.outbox
    text, template = row["payload"]["messages"]
    lines = text["text"].split("\n")
    assert lines[1].startswith("1. Panadol：") and lines[1].endswith("（已在清單中）")
    assert lines[2].startswith("2. NO STOCK：") and lines[2].endswith("（請在 App 檢查）")
    assert lines[3] == "3. GOOD：1錠，一天 3 次（早上、中午、晚上），5 天"
    assert template["type"] == "template"


def test_a_course_that_already_ended_is_marked_as_ended():
    result = _result(_med("OLD"), date_dispensed="2026-01-01")
    (text, nothing) = line_photo.list_messages(result, TODAY.isoformat(), [], str(uuid.uuid4()))
    assert text["text"].split("\n")[0] == "我讀到 1 種藥：/ I read 1 medicine:"
    assert text["text"].split("\n")[1].endswith("（療程已結束）")
    assert nothing["template"]["text"] == nothing["altText"] == line_photo.NOTHING_TEXT
    assert [a["label"] for a in nothing["template"]["actions"]] == [line_photo.CHANGE_LABEL,
                                                                    line_photo.DISCARD_LABEL]


@pytest.mark.parametrize("address", ["", "http://medcare.lan:8080"])
def test_change_items_is_always_a_button_and_never_a_link_in_the_list(monkeypatch, address):
    monkeypatch.setattr(line_photo, "APP_LINK_URL", address)
    draft_id = str(uuid.uuid4())
    (_, template) = line_photo.list_messages(_result(_med("GOOD")), TODAY.isoformat(), [], draft_id)
    assert [(a["type"], a["label"]) for a in template["template"]["actions"]] == [
        ("postback", line_photo.SAVE_LABEL), ("postback", line_photo.CHANGE_LABEL),
        ("postback", line_photo.DISCARD_LABEL)]
    for action in template["template"]["actions"]:
        assert len(action["data"]) <= 300   # LINE's limit on postback data


def test_the_buttons_fit_line_limits():
    for label in (line_photo.SAVE_LABEL, line_photo.RENEW_LABEL, line_photo.CHANGE_LABEL, line_photo.DISCARD_LABEL,
                  line_photo.OPEN_APP_LABEL):
        assert len(label) <= 20
    for text in (line_photo.BUTTON_TEXT, line_photo.RENEW_BUTTON_TEXT, line_photo.NOTHING_TEXT,
                 line_photo.OPEN_APP_TEXT):
        assert len(text) <= 160   # a buttons template without a title or an image


def test_nothing_savable_has_no_save_button(env):
    env.ocr = FakeOCR(result=_result(_med("PANADOL"), _med("NO STOCK", stock=0)))
    env.db.meds.append({"u_id": 7, "med_name": "PANADOL"})
    assert _read(env) == "read"
    (row,) = env.db.outbox
    messages = row["payload"]["messages"]
    assert [m["type"] for m in messages] == ["text", "template"]
    assert messages[1]["template"]["text"] == line_photo.NOTHING_TEXT
    assert [a["label"] for a in messages[1]["template"]["actions"]] == [line_photo.CHANGE_LABEL,
                                                                        line_photo.DISCARD_LABEL]
    assert _only_draft(env)["status"] == "pending"


def test_custom_times_and_bedtime_are_listed():
    med = _med("Q4H", schedule_time={"morning": True, "noon": True, "night": True, "bedtime": True,
                                     "before_meals": False, "after_meals": False, "custom_times": ["16:00", "06:00"]},
               times_per_day=6, days=None)
    (text, _) = line_photo.list_messages(_result(med), TODAY.isoformat(), [], str(uuid.uuid4()))
    assert text["text"].split("\n")[1] == "1. Q4H：1錠，一天 6 次（早上、中午、晚上、睡前、16:00、06:00）"


# ── kinds, blocks and the Renew button ───────────────────────────────────────

def _labels(template):
    return [action["label"] for action in template["template"]["actions"]]


def test_a_renewal_line_and_four_buttons(env):
    # A newer bag (3 Oct) of a medicine whose course ends 7 Oct, and a medicine the patient does not have yet.
    env.ocr = FakeOCR(result=_result(_med("VITACOBAL CAPSULES 0"), _med("GOOD"), date_dispensed="2026-10-03"))
    env.db.meds.append(_active("VITACOBAL CAPSULES 0"))
    assert _read(env) == "read"
    draft_id = _only_draft(env)["draft_id"]
    (row,) = env.db.outbox
    text, template = row["payload"]["messages"]
    assert text["text"].split("\n")[:3] == [
        "我讀到 2 種藥：/ I read 2 medicines:",
        "1. VITACOBAL CAPSULES 0：續藥，加 15 顆，吃到 10/12",     # the new days start after the old course
        "2. GOOD：1錠，一天 3 次（早上、中午、晚上），5 天"]
    assert _labels(template) == ["全部儲存 Save all", "續藥 Renew", "修改 Change items", "全部刪除 Discard all"]
    save, renew, change, discard = template["template"]["actions"]
    assert renew == {"type": "postback", "label": line_photo.RENEW_LABEL, "displayText": line_photo.RENEW_LABEL,
                     "data": line_photo.sign_renew(draft_id)}
    assert line_photo.verify_renew(renew["data"]) == draft_id and len(renew["data"]) <= 300
    for other in (save, change, discard):
        assert line_photo.verify_renew(other["data"]) is None
    assert line_photo.verify_save(renew["data"]) is None and line_photo.verify_discard(renew["data"]) is None
    assert line_photo.verify_change(renew["data"]) is None
    words = line_photo.BUTTON_TEXT + "\n" + line_photo.RENEW_BUTTON_TEXT
    assert template["template"]["text"] == template["altText"] == words and len(words) <= 160


def test_only_a_renewal_shows_no_save_all():
    result = _result(_med("VITACOBAL CAPSULES 0"), date_dispensed="2026-10-03")
    medicines = [_selected(_active("VITACOBAL CAPSULES 0"))]
    (text, template) = line_photo.list_messages(result, TODAY.isoformat(), medicines, str(uuid.uuid4()))
    assert text["text"].split("\n")[1] == "1. VITACOBAL CAPSULES 0：續藥，加 15 顆，吃到 10/12"
    assert _labels(template) == ["續藥 Renew", "修改 Change items", "全部刪除 Discard all"]
    assert template["template"]["text"] == template["altText"] == line_photo.RENEW_BUTTON_TEXT


def test_a_renewal_without_a_new_last_day_and_not_in_tablets():
    # No course end (a printed date ahead) and a paper without one: only pills are added, so no last day is named.
    result = _result(_med("SYRUP", dose_form="liquid"), date_dispensed="2026-10-03")
    medicines = [_selected(_active("SYRUP", dose_form="liquid", use_before="2026-12-31",
                                   prescription_meta=json.dumps({"date_dispensed": "2026-09-26"})))]
    (text, template) = line_photo.list_messages(result, TODAY.isoformat(), medicines, str(uuid.uuid4()))
    assert text["text"].split("\n")[1] == "1. SYRUP：續藥，加 15"
    assert _labels(template) == ["續藥 Renew", "修改 Change items", "全部刪除 Discard all"]


def test_marks_for_every_blocked_kind(env):
    env.ocr = FakeOCR(result=_result(
        _med("SAMEBAG"), _med("SAMEBAG"), _med("ENDED", days=5),
        _med("EXPIRED", days=30, med_use_before="2026-10-01"), date_dispensed="2026-09-20"))
    env.db.meds.append(_active("SAMEBAG", prescription_meta=json.dumps({"date_dispensed": "2026-09-20"})))
    assert _read(env) == "read"
    (row,) = env.db.outbox
    text, template = row["payload"]["messages"]
    lines = text["text"].split("\n")
    assert lines[1].startswith("1. SAMEBAG：") and lines[1].endswith("（已在清單中）")      # the same bag
    assert lines[2].startswith("2. SAMEBAG：") and lines[2].endswith("（照片上重複）")      # twice on the photo
    assert lines[3].startswith("3. ENDED：") and lines[3].endswith("（療程已結束）")        # ended 24 Sep
    assert lines[4].startswith("4. EXPIRED：") and lines[4].endswith("（藥品已過期）")      # its own date passed
    assert _labels(template) == ["修改 Change items", "全部刪除 Discard all"]
    assert template["template"]["text"] == template["altText"] == line_photo.NOTHING_TEXT


@pytest.mark.parametrize("line, medicine, mark", [
    (_med("VITACOBAL CAPSULES 0", med_use_before="2026-10-01"), {}, "（藥品已過期）"),   # its own date passed
    (_med("VITACOBAL CAPSULES 0", days=1, stock=3), {                                 # the new course ends 3 Oct
        "use_before": "2026-09-20",
        "prescription_meta": json.dumps({"date_dispensed": "2026-09-10", "days": 6, "course_end": "2026-09-20"})},
     "（療程已結束）"),
])
def test_a_blocked_renewal_has_its_mark_and_no_renew_button(line, medicine, mark):
    result = _result(line, date_dispensed="2026-10-03")
    medicines = [_selected(_active("VITACOBAL CAPSULES 0", **medicine))]
    (text, template) = line_photo.list_messages(result, TODAY.isoformat(), medicines, str(uuid.uuid4()))
    first = text["text"].split("\n")[1]
    assert first.startswith("1. VITACOBAL CAPSULES 0：") and first.endswith(mark) and "續藥" not in first
    assert _labels(template) == ["修改 Change items", "全部刪除 Discard all"]
    assert template["template"]["text"] == template["altText"] == line_photo.NOTHING_TEXT


def test_a_renewal_into_another_year_names_the_year():
    # Dispensed 27 Dec for 5 days after a course that ends 30 Dec: the new last day is 4 Jan of the next year.
    result = _result(_med("VITACOBAL CAPSULES 0"), date_dispensed="2026-12-27")
    medicines = [_selected(_active("VITACOBAL CAPSULES 0", use_before="2026-12-30", prescription_meta=json.dumps(
        {"date_dispensed": "2026-12-20", "days": 6, "course_end": "2026-12-30"})))]
    (text, _) = line_photo.list_messages(result, "2026-12-28", medicines, str(uuid.uuid4()))
    assert text["text"].split("\n")[1] == "1. VITACOBAL CAPSULES 0：續藥，加 15 顆，吃到 2027/1/4"
    # The same year keeps the short form.
    (text, _) = line_photo.list_messages(result, "2026-12-28", [_selected(_active(
        "VITACOBAL CAPSULES 0", use_before="2026-12-25", prescription_meta=json.dumps(
            {"date_dispensed": "2026-12-20", "days": 6, "course_end": "2026-12-25"})))], str(uuid.uuid4()))
    assert text["text"].split("\n")[1] == "1. VITACOBAL CAPSULES 0：續藥，加 15 顆，吃到 12/31"


def test_the_open_sentence_can_be_left_out():
    result = _result(_med("GOOD"))
    (made, _) = line_photo.list_messages(result, TODAY.isoformat(), [], str(uuid.uuid4()))
    (fresh, _) = line_photo.list_messages(result, TODAY.isoformat(), [], str(uuid.uuid4()), open_text=False)
    open_line = line_photo.OPEN_TEXT.format(hours=line_photo.LINE_PHOTO_SESSION_HOURS)
    assert made["text"].split("\n")[-2:] == [line_photo.FOOTER_TEXT, open_line]
    assert fresh["text"].split("\n")[-1] == line_photo.FOOTER_TEXT and open_line not in fresh["text"]
    assert made["text"].replace("\n" + open_line, "") == fresh["text"]


def test_a_limit_the_paper_states_again_is_read_from_the_medicine(env):
    # 一天3-4次: with the stored maximum of 4 (read by _active_medicines) a plain renewal; with the default, a check.
    env.ocr = FakeOCR(result=_result(_med("VITACOBAL CAPSULES 0", max_per_day=4), date_dispensed="2026-10-03"))
    env.db.meds.append(_active("VITACOBAL CAPSULES 0", max_daily_doses=4))
    assert _read(env) == "read"
    (row,) = env.db.outbox
    assert row["payload"]["messages"][0]["text"].split("\n")[1] == "1. VITACOBAL CAPSULES 0：續藥，加 15 顆，吃到 10/12"
    result = _result(_med("VITACOBAL CAPSULES 0", max_per_day=4), date_dispensed="2026-10-03")
    (text, template) = line_photo.list_messages(result, TODAY.isoformat(), [_selected(_active("VITACOBAL CAPSULES 0"))],
                                                str(uuid.uuid4()))
    assert text["text"].split("\n")[1].endswith("（請在 App 檢查）")
    assert _labels(template) == ["修改 Change items", "全部刪除 Discard all"]


def test_two_medicines_with_the_name_never_get_a_renew_button():
    result = _result(_med("VITACOBAL CAPSULES 0"), _med("GOOD"), date_dispensed="2026-10-03")
    medicines = [_selected(_active("VITACOBAL CAPSULES 0", med_id=5)),
                 _selected(_active("VITACOBAL CAPSULES 0", med_id=6))]
    (text, template) = line_photo.list_messages(result, TODAY.isoformat(), medicines, str(uuid.uuid4()))
    assert text["text"].split("\n")[1] == "1. VITACOBAL CAPSULES 0：1錠，一天 3 次（早上、中午、晚上），5 天（請在 App 檢查）"
    assert _labels(template) == ["全部儲存 Save all", "修改 Change items", "全部刪除 Discard all"]
    assert template["template"]["text"] == line_photo.BUTTON_TEXT


# ── reads a restart or a shutdown cut off ────────────────────────────────────

def _stored(env, status, minutes_old, u_id=7):
    draft_id = str(uuid.uuid4())
    env.db.drafts[draft_id] = {"draft_id": draft_id, "u_id": u_id, "line_message_id": f"m-{draft_id[:8]}",
                               "status": status, "result": None, "error_code": None,
                               "created_at": datetime.datetime.now(UTC) - datetime.timedelta(minutes=minutes_old)}
    return draft_id


def test_sweep_marks_stale_reading_drafts_and_answers(env, caplog):
    caplog.set_level(logging.DEBUG)
    env.db.users.append({"u_id": 9, "line_id": None, "user_active": True})   # unlinked since: nobody to answer
    stale = _stored(env, "reading", 4)
    unlinked = _stored(env, "reading", 60, u_id=9)
    assert asyncio.run(line_photo.sweep_stale(env.db)) == 2

    for draft_id in (stale, unlinked):
        assert (env.db.drafts[draft_id]["status"], env.db.drafts[draft_id]["error_code"]) == ("failed", "interrupted")
    (row,) = env.db.outbox
    assert row["dedupe_key"] == f"line_photo:{stale}:interrupted"
    assert (row["kind"], row["priority"], row["u_id"], row["recipient_line_id"], row["recipient_contact_id"]) == \
        ("line_photo", 1, 7, PATIENT, None)
    assert _texts(row) == [line_photo.BUSY_TEXT]
    assert "reply_token" not in row["payload"]          # long past the reply window: it goes by push
    assert env.wakes == [1]

    # Run again (a second restart): nothing more is marked or sent.
    assert asyncio.run(line_photo.sweep_stale(env.db)) == 0
    assert len(env.db.outbox) == 1

    lines = [r.getMessage() for r in caplog.records if r.getMessage().startswith("[LINE] photo")]
    assert lines == ["[LINE] photo: 2 interrupted reads marked failed",
                     "[LINE] photo: 0 interrupted reads marked failed"]
    for secret in (PATIENT, stale, unlinked):
        assert secret not in caplog.text


def test_sweep_ignores_recent_and_finished_drafts(env):
    recent = _stored(env, "reading", 1)
    finished = {status: _stored(env, status, 60) for status in ("pending", "saved", "failed", "refused")}
    assert asyncio.run(line_photo.sweep_stale(env.db)) == 0
    assert env.db.drafts[recent]["status"] == "reading"
    assert {status: env.db.drafts[d]["status"] for status, d in finished.items()} == \
        {status: status for status in finished}
    assert env.db.outbox == [] and env.wakes == []


# ── the Save all postback data ───────────────────────────────────────────────

def test_sign_and_verify_save():
    draft_id = str(uuid.uuid4())
    data = line_photo.sign_save(draft_id)
    assert data.startswith(f"action=line_photo_save&id={draft_id}&s=") and len(data.split("&s=")[1]) == 16
    assert line_photo.verify_save(data) == draft_id

    other = str(uuid.uuid4())
    signature = data.split("&s=")[1]
    flipped = signature[:-1] + ("0" if signature[-1] != "0" else "1")
    assert line_photo.verify_save(data[:-1] + flipped[-1]) is None                         # tampered signature
    assert line_photo.verify_save(f"action=line_photo_save&id={other}&s={signature}") is None   # another draft
    assert line_photo.verify_save(data + "&x=" + "a" * 300) is None                         # too long
    assert line_photo.verify_save(data + "&x=1") is None                                   # an extra key
    assert line_photo.verify_save(data + "&id=" + draft_id) is None                        # a repeated key
    assert line_photo.verify_save(data.replace("line_photo_save", "dose_confirm", 1)) is None   # wrong action
    upper = draft_id.upper()
    assert line_photo.verify_save(line_photo.sign_save(upper)) is None                     # not a canonical UUID
    assert line_photo.verify_save(dose_confirmation.sign_postback("dose_confirm", draft_id, "taken", 3)) is None
    assert line_photo.verify_save(None) is None and line_photo.verify_save("") is None
    assert len(line_photo.sign_save(draft_id)) <= 300


def test_dose_confirmation_ignores_save_data():
    assert dose_confirmation.verify_postback(line_photo.sign_save(str(uuid.uuid4()))) is None


# ── logs ─────────────────────────────────────────────────────────────────────

def test_photo_logs_carry_no_ids_or_names(env, caplog):
    caplog.set_level(logging.DEBUG)
    env.ocr = FakeOCR(result=_result(_med("SECRETMEDNAME")))
    assert _read(env) == "read"
    env.db.consent[7] = False
    assert _receive(_image(message_id="MSG-2")) == "consent"
    env.db.contacts.append({"line_id": "U-family-1", "relationship": "child"})
    assert _receive(_image(user="U-family-1")) == "family"
    text = "\n".join(r.getMessage() for r in caplog.records)
    draft_id = _only_draft(env)["draft_id"]
    for secret in (PATIENT, TOKEN, MESSAGE, "MSG-2", "U-family-1", "SECRETMEDNAME", draft_id):
        assert secret not in text
    photo_lines = [r.getMessage() for r in caplog.records if r.getMessage().startswith("[LINE] photo")]
    assert photo_lines == ["[LINE] photo: read", "[LINE] photo: consent", "[LINE] photo: family"]


# ── the webhook ──────────────────────────────────────────────────────────────

def _signed(events):
    body = json.dumps({"events": events}).encode()
    signature = base64.b64encode(hmac.new(b"secret", body, hashlib.sha256).digest()).decode()

    async def receive():
        return {"type": "http.request", "body": body, "more_body": False}

    return Request({"type": "http", "headers": [(b"x-line-signature", signature.encode())]}, receive)


def test_webhook_routes_images_before_the_text_skip(monkeypatch, caplog):
    seen = []

    async def receive(event, received_at):
        seen.append((event["message"]["id"], received_at))
        if event["message"]["id"] == "bad":
            raise RuntimeError("secret detail U-patient")
        return "reading"

    class Connection:
        async def fetchrow(self, query, *args):
            assert "FROM family_contacts" in query
            seen.append(("code", args))
            return None

    class Acquire:
        async def __aenter__(self):
            return Connection()

        async def __aexit__(self, *exc):
            return False

    replies = []
    service = types.SimpleNamespace(reply_text=lambda token, to, text: replies.append(text))
    monkeypatch.setattr(api_notify, "LINE_CHANNEL_SECRET", "secret")
    monkeypatch.setattr(api_notify, "get_pool", lambda: types.SimpleNamespace(acquire=lambda: Acquire()))
    monkeypatch.setattr(api_notify.LineService, "get_instance", classmethod(lambda cls: service))
    monkeypatch.setattr(api_notify.line_photo, "receive", receive)
    caplog.set_level(logging.INFO)

    events = [_image(message_id="bad"), _image(message_id="good"),
              {"type": "message", "message": {"type": "text", "text": "abcd"}, "replyToken": TOKEN,
               "source": {"type": "user", "userId": PATIENT}},
              {"type": "message", "message": {"type": "sticker"}, "replyToken": TOKEN,
               "source": {"type": "user", "userId": PATIENT}}]
    before = datetime.datetime.now(UTC)
    assert asyncio.run(api_notify.line_webhook(_signed(events))) == {"status": "ok"}

    assert [s[0] for s in seen] == ["bad", "good", "code"]
    assert seen[0][1] == seen[1][1] and seen[0][1] >= before        # the webhook's own receive time
    assert seen[2][1] == ("ABCD",)
    assert replies == ["驗證碼無效，請確認後重新輸入。/ Invalid verification code."]
    logged = "\n".join(r.getMessage() for r in caplog.records)
    assert "[LINE] photo handling failed: RuntimeError" in logged and "secret detail" not in logged


# ── the background task holder ───────────────────────────────────────────────

def test_spawn_keeps_the_task_until_it_ends():
    async def main():
        done = asyncio.Event()

        async def job():
            await done.wait()
            return "x"

        task = line_photo._spawn(job())
        assert task in line_photo._tasks
        done.set()
        assert await task == "x"
        await asyncio.sleep(0)
        assert task not in line_photo._tasks

    asyncio.run(main())
