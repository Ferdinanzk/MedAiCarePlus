"""Medicine photos over LINE (docs/superpowers/plans/2026-11-08-line-medicine-photo.md, Task 3).

A patient sends a photo of a medicine bag in a one-to-one chat. `receive` (called inline by the webhook) checks who
sent it, the patient's consent and the hourly limit, and writes one `line_photo_draft` row per photo; `process` (a
background task) downloads the photo, reads it with the OCR and answers with the list (each medicine's kind and
block, scan_rules.sort_drafts against the patient's medicines) and its buttons: Save all (new medicines), Renew (the
plain renewals of medicines the patient has, 29 Nov 2026), Change items (answered with a message that sends the
patient to the app; it carries a link to the Scan page when APP_LINK_URL is set) and Discard all. Nothing is saved
or renewed until the patient presses Save all or Renew (`handle_save`: what the Scan page would do, in one
transaction) or saves on the Scan page. Save all renews nothing; Renew saves nothing new.

One photo is one session (14 Nov 2026). It stays open for LINE_PHOTO_SESSION_HOURS and ends when everything on the
list is saved or renewed, when the patient confirms on the Scan page, or with Discard all (LINE or the Scan page),
which drops only this list: the patient's medicines are never touched. A press that leaves medicines out (for a
check, or for the other button) keeps the session open for them: the draft then keeps only those medicines, so
nothing on it can be saved or renewed twice. After the end every button only answers that the list is finished.

The photo is never stored or logged. Logs never hold LINE user ids, reply tokens, message ids, OCR text or medicine
names: one line per photo, `[LINE] photo: <outcome>`, and one per button press, `[LINE] photo save: <outcome>`."""

import asyncio
import hashlib
import hmac
import json
import logging
import uuid
from datetime import datetime, timezone
from urllib.parse import parse_qsl

from pydantic import ValidationError

from app.config import APP_LINK_URL, LINE_PHOTO_SESSION_HOURS, OCR_GEMINI_IMAGE_BUDGET, OLLAMA_TIMEOUT, SECRET_KEY
from app.database import get_pool
from app.routers.api_medications import MedicationPayload, RenewError, insert_medication, renew_medication
from app.services import consent_service, memory, outbox, scan_rules
from app.services.line_service import LineService
from app.services.ocr_service import OCRService, OCRServiceError

log = logging.getLogger(__name__)

KIND = "line_photo"
PRIORITY = 1
MAX_BYTES = 10 * 1024 * 1024
PER_HOUR = 10
LOADING_SECONDS = 60
STALE_MINUTES = 3        # a read still `reading` this long after its photo came was cut off (a restart, a shutdown)
SAVE_ACTION = "line_photo_save"
RENEW_ACTION = "line_photo_renew"
DISCARD_ACTION = "line_photo_discard"
CHANGE_ACTION = "line_photo_change"
PRESS_LOCK = 4711        # the namespace of the per-patient advisory lock a Save all or Renew press takes
_SIG_HEX = 16
_MAX_DATA = 300          # LINE's limit on postback data
_MAX_TEXT = 5000         # LINE's limit on a text message

NOT_LINKED_TEXT = "請先在 App 裡連結您的 LINE。/ Please link your LINE in the app first."
FAMILY_TEXT = "只有病人本人可以用照片新增藥物。/ Only the patient can add medicines by photo."
CONSENT_TEXT = "請先打開 App 並同意使用條款。/ Please open the app and accept the terms first."
TOO_MANY_TEXT = "目前照片太多，請稍後再試。/ Too many photos right now, please try again later."
TOO_BIG_TEXT = "這張照片太大了，請傳小一點的照片。/ This photo is too large. Please send a smaller one."
UNREADABLE_TEXT = "我看不清楚這張照片，請在光線好的地方再拍一次。/ I couldn't read this photo. Please take it again in good light."
BUSY_TEXT = "讀取服務現在忙碌中，請過幾分鐘再傳一次。/ The reader is busy right now. Please send the photo again in a few minutes."
FOOTER_TEXT = "要修改的話，請打開 App 的掃描頁。/ To change them, open the Scan page in the app."
NOTHING_TEXT = "沒有可以直接儲存的藥，請打開 App 的掃描頁檢查。/ Nothing can be saved directly. Please check on the Scan page in the app."
SAVED_TEXT = "已儲存 {n} 種藥。/ Saved {n} medicines."
SAVED_ONE_TEXT = "已儲存 1 種藥。/ Saved 1 medicine."
SAVED_NONE_TEXT = "沒有新的藥需要儲存。/ Nothing new to save."
ALREADY_TEXT = "已經儲存過了。/ Already saved."
EXPIRED_TEXT = "這份清單已過期，請重新傳送照片。/ This list has expired. Please send the photo again."
SAVE_FAILED_TEXT = "儲存失敗，請在 App 的掃描頁再試一次。/ Couldn't save. Please try again on the Scan page in the app."
RENEWED_TEXT = "已續藥 {n} 種。/ Renewed {n} medicines."
RENEWED_ONE_TEXT = "已續藥 1 種。/ Renewed 1 medicine."
RENEWED_NONE_TEXT = "沒有可以續藥的藥。/ Nothing to renew."
SKIPPED_DUPLICATE = "{name}（已在清單中 / already saved）"
SKIPPED_CHECK = "{name}（請在 App 檢查 / check in the app）"
SKIPPED_REPEATED = "{name}（照片上重複 / twice on the photo）"
SKIPPED_ENDED = "{name}（療程已結束 / course ended）"
SKIPPED_EXPIRED = "{name}（藥品已過期 / past its date）"
SKIPPED_RENEW = "{name}（等您按「續藥」/ waits for Renew）"
SKIPPED_SAVE = "{name}（等您按「全部儲存」/ waits for Save all）"
SAVE_LABEL = "全部儲存 Save all"
RENEW_LABEL = "續藥 Renew"
CHANGE_LABEL = "修改 Change items"
DISCARD_LABEL = "全部刪除 Discard all"
BUTTON_TEXT = "按「全部儲存」就會加入您的藥物清單。"
RENEW_BUTTON_TEXT = "按「續藥」會把新藥加到原本的藥，並延長服藥日。"
OPEN_TEXT = "這份清單保留 {hours} 小時。/ This list stays open for {hours} hours."
LEFT_TEXT = "還有 {n} 種藥等您在 App 的掃描頁檢查。/ {n} more to check on the Scan page in the app."
DISCARDED_TEXT = ("已刪除這份清單。已經儲存的藥不受影響。/ This list was discarded. "
                  "Medicines already saved stay as they are.")
GONE_TEXT = "這份清單已刪除。/ This list was already discarded."
CHANGE_TEXT = ("要修改這份清單，請打開 App。首頁會出現 LINE 的清單，按「現在檢查」就可以修改、新增或移除藥物，再儲存。"
               "沒有出現的話，請到掃描頁，按「來自 LINE」那一列的「開啟」。/ To change this list, open the app. Its home "
               "page shows the list from LINE: press Review now to change, add or remove medicines, then save. "
               "If it does not show, go to the Scan page and press Open on the From LINE row.")
OPEN_APP_TEXT = "按下面的按鈕打開 App。/ Press the button to open the app."
OPEN_APP_LABEL = "打開 App Open the app"
PRESS_FAILED_TEXT = "現在無法處理，請再按一次。/ That didn't work. Please press the button again."

# OCR codes that mean the photo itself could not be read; every other failure is the reader's.
UNREADABLE_CODES = frozenset({"invalid_image", "ocr_no_prescription_text", "ocr_incomplete_schedule"})
SLOT_WORDS = {"morning": "早上", "noon": "中午", "night": "晚上", "bedtime": "睡前"}
DUPLICATE_MARK = "（已在清單中）"
CHECK_MARK = "（請在 App 檢查）"
REPEATED_MARK = "（照片上重複）"
ENDED_MARK = "（療程已結束）"
EXPIRED_MARK = "（藥品已過期）"
# A line's mark and the reason a press names it by. Repeated and same-bag lines are dropped from the session.
_SKIPPED = {REPEATED_MARK: SKIPPED_REPEATED, DUPLICATE_MARK: SKIPPED_DUPLICATE, EXPIRED_MARK: SKIPPED_EXPIRED,
            ENDED_MARK: SKIPPED_ENDED, CHECK_MARK: SKIPPED_CHECK}
_DROPPED = (REPEATED_MARK, DUPLICATE_MARK)

_tasks: set = set()


def _spawn(coro) -> asyncio.Task:
    task = asyncio.get_running_loop().create_task(coro)
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    return task


def _logged(outcome: str) -> str:
    log.info("[LINE] photo: %s", outcome)
    return outcome


def _text(text: str) -> dict:
    return {"type": "text", "text": text[:_MAX_TEXT]}


# ── the Save all postback data ──

def _signature(action: str, draft_id: str) -> str:
    message = f"{action}|{draft_id}".encode("utf-8")
    return hmac.new(SECRET_KEY.encode("utf-8"), message, hashlib.sha256).hexdigest()[:_SIG_HEX]


def _sign(action: str, draft_id: str) -> str:
    return f"action={action}&id={draft_id}&s={_signature(action, draft_id)}"


def sign_save(draft_id: str) -> str:
    return _sign(SAVE_ACTION, draft_id)


def sign_discard(draft_id: str) -> str:
    return _sign(DISCARD_ACTION, draft_id)


def verify_save(data: str) -> str | None:
    """The draft id of an untampered Save all postback, else None."""
    return _verify(data, SAVE_ACTION)


def verify_discard(data: str) -> str | None:
    """The draft id of an untampered Discard all postback, else None."""
    return _verify(data, DISCARD_ACTION)


def sign_change(draft_id: str) -> str:
    return _sign(CHANGE_ACTION, draft_id)


def verify_change(data: str) -> str | None:
    """The draft id of an untampered Change items postback, else None."""
    return _verify(data, CHANGE_ACTION)


def sign_renew(draft_id: str) -> str:
    return _sign(RENEW_ACTION, draft_id)


def verify_renew(data: str) -> str | None:
    """The draft id of an untampered Renew postback, else None."""
    return _verify(data, RENEW_ACTION)


def _verify(data: str, action: str) -> str | None:
    if not isinstance(data, str) or len(data) > _MAX_DATA:
        return None
    try:
        pairs = parse_qsl(data, keep_blank_values=True, strict_parsing=True)
    except ValueError:
        return None
    fields = dict(pairs)
    if len(pairs) != len(fields) or set(fields) != {"action", "id", "s"} or fields["action"] != action:
        return None
    draft_id = fields["id"]
    try:
        if str(uuid.UUID(draft_id)) != draft_id:
            return None
    except ValueError:
        return None
    if not hmac.compare_digest(_signature(action, draft_id).encode(), fields["s"].encode("utf-8")):
        return None
    return draft_id


# ── the list ──

def _line(index: int, draft: dict) -> str:
    med = draft["source"]
    amount = med.get("amount_each_intake")
    if not isinstance(amount, str) or amount.strip() in ("", "N/A"):
        amount = f"每次 {draft['unitsPerDose']}"
    if draft["asNeeded"]:
        times = "需要時服用"
    else:
        names = [SLOT_WORDS[slot] for slot in scan_rules.TIME_SLOTS if draft["slots"].get(slot)]
        names += draft["customTimes"]
        times = f"一天 {len(names)} 次（{'、'.join(names)}）" if names else ""
    days = f"{draft['days']} 天" if draft["days"] else ""
    parts = [part for part in (amount, times, days) if part]
    return f"{index}. {draft['name']}" + (f"：{'，'.join(parts)}" if parts else "")


def _renewal_line(index: int, draft: dict, today: str) -> str:
    """A plain renewal: the pills added and, when it moves, the new last day (with its year when that is not
    this year)."""
    renewal = draft["renewal"]
    unit = " 顆" if draft["doseForm"] == "solid_oral" else ""
    line = f"{index}. {draft['name']}：續藥，加 {scan_rules._js_str(renewal['addPills'])}{unit}"
    if renewal["newLastDay"]:
        year, month, day = renewal["newLastDay"].split("-")
        line += f"，吃到 {int(month)}/{int(day)}" if year == today[:4] else f"，吃到 {year}/{int(month)}/{int(day)}"
    return line


def _mark(draft: dict, today: str) -> str | None:
    """Why a sorted draft cannot be saved or renewed from LINE as it stands, as its list mark; None for a new
    medicine Save all saves and for a renewal Renew renews."""
    kind, block = draft["kind"], draft["block"]
    if kind == "repeated":
        return REPEATED_MARK
    if kind == "same_bag":
        return DUPLICATE_MARK
    if block == "expired":
        return EXPIRED_MARK
    if block == "ended":
        return ENDED_MARK
    if kind == "renew":
        return None
    if kind == "renew_check" or not draft["include"] or scan_rules.card_problem(draft, today) is not None:
        return CHECK_MARK
    return None


def _sorted_drafts(result: dict, today: str, medicines: list[dict]) -> list[dict]:
    return scan_rules.sort_drafts(
        [scan_rules.draft_from(med, result, today) for med in scan_rules.medicines_of(result)],
        medicines, result, today)


def _button(label: str, data: str) -> dict:
    return {"type": "postback", "label": label, "displayText": label, "data": data}


def list_messages(result: dict, today: str, medicines: list[dict], draft_id: str, open_text: bool = True) -> list[dict]:
    """The list and its buttons. `medicines`: the patient's medicines (`_active_medicines`). `open_text`: say how
    long the list stays open (only when the list is made; the fresh list after a partial press keeps that time)."""
    drafts = _sorted_drafts(result, today, medicines)
    lines = [f"我讀到 {len(drafts)} 種藥：/ I read {len(drafts)} medicine{'' if len(drafts) == 1 else 's'}:"]
    savable = renewable = False
    for index, draft in enumerate(drafts, 1):
        mark = _mark(draft, today)
        if mark is None and draft["kind"] == "renew":
            renewable = True
            lines.append(_renewal_line(index, draft, today))
            continue
        savable = savable or mark is None
        lines.append(_line(index, draft) + (mark or ""))
    lines.append(FOOTER_TEXT)
    if open_text:
        lines.append(OPEN_TEXT.format(hours=LINE_PHOTO_SESSION_HOURS))
    actions = []
    if savable:
        actions.append(_button(SAVE_LABEL, sign_save(draft_id)))
    if renewable:
        actions.append(_button(RENEW_LABEL, sign_renew(draft_id)))
    actions.append(_button(CHANGE_LABEL, sign_change(draft_id)))
    actions.append(_button(DISCARD_LABEL, sign_discard(draft_id)))
    text = "\n".join(words for words, shown in ((BUTTON_TEXT, savable), (RENEW_BUTTON_TEXT, renewable))
                     if shown) or NOTHING_TEXT
    return [_text("\n".join(lines)),
            {"type": "template", "altText": text, "template": {"type": "buttons", "text": text, "actions": actions}}]


def change_link(draft_id: str) -> str:
    """Where Change items sends the patient: the Scan page with this list open. A patient who is not logged in there
    (LINE's own browser usually is not) logs in first and lands on the dashboard, whose pop-up offers this list."""
    return f"{APP_LINK_URL}/scan?line={draft_id}"


def change_messages(draft_id: str) -> list[dict]:
    """The answer to Change items: go to the app. With APP_LINK_URL set, a button opens this list there."""
    messages = [_text(CHANGE_TEXT)]
    if APP_LINK_URL:
        messages.append({"type": "template", "altText": OPEN_APP_TEXT, "template": {
            "type": "buttons", "text": OPEN_APP_TEXT,
            "actions": [{"type": "uri", "label": OPEN_APP_LABEL, "uri": change_link(draft_id)}]}})
    return messages


# ── answers ──

async def _answer(conn, u_id: int, sender: str, messages: list[dict], dedupe_key: str,
                  reply_token: str | None, received_at: datetime) -> None:
    await outbox.enqueue(conn, u_id=u_id, recipient_line_id=sender, kind=KIND, priority=PRIORITY,
                         messages=messages, dedupe_key=dedupe_key, reply_token=reply_token,
                         received_at=received_at)


async def _fail(draft_id: str, u_id: int, sender: str, reply_token: str | None, received_at: datetime,
                outcome: str, error_code: str, text: str, status: str = "failed", quiet: bool = False) -> str:
    """Mark the draft and answer `text`. `quiet`: the caller logs the photo's one line itself."""
    async with get_pool().acquire() as conn:
        async with conn.transaction():
            await conn.execute("UPDATE line_photo_draft SET status = $2, error_code = $3 WHERE draft_id = $1",
                               draft_id, status, error_code)
            await _answer(conn, u_id, sender, [_text(text)], f"line_photo:{draft_id}:{outcome}",
                          reply_token, received_at)
    outbox.wake()
    return outcome if quiet else _logged(outcome)


# ── receiving ──

async def receive(event: dict, received_at: datetime) -> str:
    """Handle one image event. Returns its outcome; `reading` means `process` now runs in the background and logs
    the photo's one line when it ends (every other outcome is logged here)."""
    source = event.get("source") or {}
    sender = source.get("userId") or ""
    if source.get("type") != "user" or not sender:
        return _logged("ignored")
    message = event.get("message") or {}
    message_id = str(message.get("id") or "")
    reply_token = event.get("replyToken")
    line_svc = LineService.get_instance()

    async with get_pool().acquire() as conn:
        patients = await conn.fetch('SELECT u_id FROM "user" WHERE line_id = $1 AND user_active = TRUE', sender)
        family = not patients and await conn.fetchval(
            "SELECT 1 FROM family_contacts WHERE line_id = $1 AND relationship IS DISTINCT FROM 'user' LIMIT 1",
            sender) is not None
    if len(patients) != 1:
        if family:
            outcome, text = "family", FAMILY_TEXT
        else:   # two active accounts on one LINE id get the unlinked answer, but their own outcome in the log
            outcome, text = ("shared_line_id" if patients else "not_linked"), NOT_LINKED_TEXT
        await asyncio.to_thread(line_svc.reply_text, reply_token, sender, text)
        return _logged(outcome)
    u_id = patients[0]["u_id"]

    if not consent_service.is_current(await consent_service.get_state(u_id), "core"):
        async with get_pool().acquire() as conn:
            await _answer(conn, u_id, sender, [_text(CONSENT_TEXT)], f"line_photo:msg:{message_id}:consent",
                          reply_token, received_at)
        outbox.wake()
        return _logged("consent")

    draft_id = str(uuid.uuid4())
    async with get_pool().acquire() as conn:
        inserted = await conn.fetchval(
            "INSERT INTO line_photo_draft (draft_id, u_id, line_message_id, expires_at) "
            "VALUES ($1::uuid, $2, $3, NOW() + make_interval(hours => $4)) "
            "ON CONFLICT (line_message_id) DO NOTHING RETURNING draft_id",
            draft_id, u_id, message_id, LINE_PHOTO_SESSION_HOURS)
        if inserted is None:
            return _logged("duplicate")
        recent = await conn.fetchval(
            "SELECT count(*) FROM line_photo_draft WHERE u_id = $1 AND created_at > NOW() - INTERVAL '1 hour'",
            u_id)
    if recent > PER_HOUR:
        return await _fail(draft_id, u_id, sender, reply_token, received_at, "too_many", "too_many",
                           TOO_MANY_TEXT, status="refused")
    if (message.get("contentProvider") or {}).get("type") != "line":
        return await _fail(draft_id, u_id, sender, reply_token, received_at, "external", "external",
                           UNREADABLE_TEXT)
    _spawn(process(draft_id, u_id, sender, message_id, reply_token, received_at))
    return "reading"


# ── reading ──

async def process(draft_id: str, u_id: int, sender: str, message_id: str, reply_token: str | None,
                  received_at: datetime) -> str:
    """Download, read and answer one photo (a background task). Returns the outcome it logged."""
    try:
        return await _process(draft_id, u_id, sender, message_id, reply_token, received_at)
    except Exception as exc:   # a database failure or an unexpected OCR value: logged by type only, never the details
        error = type(exc).__name__
    try:   # the patient still gets an answer; once only, a second failure is only logged
        await _fail(draft_id, u_id, sender, reply_token, received_at, "error", "error", BUSY_TEXT, quiet=True)
    except Exception as again:
        log.warning("[LINE] photo: error (%s), not answered (%s)", error, type(again).__name__)
        return "error"
    log.warning("[LINE] photo: error (%s)", error)
    return "error"


async def _process(draft_id: str, u_id: int, sender: str, message_id: str, reply_token: str | None,
                   received_at: datetime) -> str:
    def fail(outcome: str, error_code: str, text: str):
        return _fail(draft_id, u_id, sender, reply_token, received_at, outcome, error_code, text)

    line_svc = LineService.get_instance()
    await asyncio.to_thread(line_svc.start_loading, sender, LOADING_SECONDS)
    status, photo = await asyncio.to_thread(line_svc.get_content, message_id, MAX_BYTES)
    if status == "too_large":
        return await fail("too_large", "too_large", TOO_BIG_TEXT)
    if status != "ok":
        return await fail("download_failed", "download_failed", BUSY_TEXT)

    svc = OCRService.get_instance()
    timeout = OCR_GEMINI_IMAGE_BUDGET if svc.gemini_api_key else OLLAMA_TIMEOUT
    try:
        result = await asyncio.wait_for(asyncio.to_thread(svc.process_image, photo), timeout)
    except OCRServiceError as exc:
        if exc.code in UNREADABLE_CODES:
            return await fail("unreadable", exc.code, UNREADABLE_TEXT)
        return await fail("busy", exc.code, BUSY_TEXT)
    except asyncio.TimeoutError:
        return await fail("busy", "ocr_timeout", BUSY_TEXT)
    except Exception:
        return await fail("busy", "ocr_error", BUSY_TEXT)

    async with get_pool().acquire() as conn:
        async with conn.transaction():
            await conn.execute(
                "UPDATE line_photo_draft SET status = 'pending', result = $2::jsonb WHERE draft_id = $1",
                draft_id, json.dumps(result, ensure_ascii=False))
            medicines = await _active_medicines(conn, u_id)
            messages = list_messages(result, memory.local_today().isoformat(), medicines, draft_id)
            await _answer(conn, u_id, sender, messages, f"line_photo:{draft_id}:read", reply_token, received_at)
    outbox.wake()
    return _logged("read")


async def sweep_stale(conn) -> int:
    """At start-up: drafts still `reading` STALE_MINUTES after their photo came were cut off (a restart or a shutdown
    mid-read; nothing will finish them). Marks them failed (`interrupted`) and answers the busy text by push to the
    owner's current LINE id (none when it is unlinked since). Returns how many were marked."""
    async with conn.transaction():
        rows = await conn.fetch(
            "UPDATE line_photo_draft SET status = 'failed', error_code = 'interrupted' "
            "WHERE status = 'reading' AND created_at < NOW() - make_interval(mins => $1) "
            'RETURNING draft_id, u_id, (SELECT line_id FROM "user" u WHERE u.u_id = line_photo_draft.u_id) AS line_id',
            STALE_MINUTES)
        answered = 0
        for row in rows:
            if row["line_id"] is None:
                continue
            await _answer(conn, row["u_id"], row["line_id"], [_text(BUSY_TEXT)],
                          f"line_photo:{row['draft_id']}:interrupted", None, None)
            answered += 1
    if answered:
        outbox.wake()
    log.info("[LINE] photo: %d interrupted reads marked failed", len(rows))
    return len(rows)


async def _active_medicines(conn, u_id: int, lock: bool = False) -> list[dict]:
    """The medicines the Scan page sorts against: every one not archived, as the database gives them (JSONB as
    text, NUMERIC as Decimal); scan_rules.sort_drafts makes each one safe itself. `lock` (a press): the rows are
    locked FOR UPDATE, in med_id order, until the press's transaction ends."""
    return [dict(row) for row in await conn.fetch(
        "SELECT med_id AS id, med_name AS name, dosage, dose_form, units_per_dose, schedule_time, use_before, "
        "pills_remaining, prescription_meta, min_interval_minutes, max_daily_doses "
        "FROM medication WHERE u_id = $1 AND is_active IS NOT FALSE "
        "ORDER BY med_id" + (" FOR UPDATE" if lock else ""), u_id)]


# ── Save all ──

def _save_logged(outcome: str) -> str:
    log.info("[LINE] photo save: %s", outcome)
    return outcome


async def _press_drafts(conn, u_id: int, result: dict, action: str, today: str) -> tuple[str, list[dict]]:
    """Save all (`save`: insert every new medicine the Scan page would save as it stands) or Renew (`renew`: renew
    every plain renewal). The kinds are worked out again here, against the patient's medicines as they are now
    (locked until the press ends). Returns the answer, which names each line left out with its reason, and the
    medicines still to handle (those keep the session open); repeated and same-bag lines are dropped."""
    drafts = _sorted_drafts(result, today, await _active_medicines(conn, u_id, lock=True))
    done, to_check, left, skipped = 0, 0, [], []

    def leave(reason: str, name: str, draft: dict) -> None:
        nonlocal to_check
        skipped.append(reason.format(name=name))
        left.append(draft["source"])
        if reason not in (SKIPPED_RENEW, SKIPPED_SAVE):   # a line waiting for a button needs no look in the app
            to_check += 1

    for draft in drafts:
        name = draft["name"].strip()
        mark = _mark(draft, today)
        if mark in _DROPPED:
            skipped.append(_SKIPPED[mark].format(name=name))
            continue
        if mark is not None:
            leave(_SKIPPED[mark], name, draft)
            continue
        renewal = draft["kind"] == "renew"
        if renewal != (action == "renew"):   # it waits for the other button
            leave(SKIPPED_SAVE if action == "renew" else SKIPPED_RENEW, name, draft)
            continue
        made = scan_rules.renewal_payload(draft, result) if renewal else scan_rules.medication_payload(draft, result)
        try:
            payload = MedicationPayload(**made)
        except ValidationError:
            leave(SKIPPED_CHECK, name, draft)
            continue
        if not renewal:
            await insert_medication(conn, u_id, payload)
            done += 1
            continue
        try:   # every refusal comes before its first write: nothing of this line is half-written
            await renew_medication(conn, u_id, draft["renewal"]["medId"], payload, apply_way=False)
        except RenewError as exc:
            if exc.code == "same_bag":   # renewed from this bag meanwhile (another photo, the Scan page)
                skipped.append(SKIPPED_DUPLICATE.format(name=name))
            else:
                leave(SKIPPED_CHECK, name, draft)
            continue
        done += 1
    if action == "renew":
        head = RENEWED_NONE_TEXT if done == 0 else RENEWED_ONE_TEXT if done == 1 else RENEWED_TEXT.format(n=done)
    else:
        head = SAVED_NONE_TEXT if done == 0 else SAVED_ONE_TEXT if done == 1 else SAVED_TEXT.format(n=done)
    if to_check:
        skipped.append(LEFT_TEXT.format(n=to_check))
        if APP_LINK_URL:
            skipped.append(APP_LINK_URL + "/scan")
    return "\n".join([head, *skipped]), left


def _pressable(messages: list[dict]) -> bool:
    """Whether a list (`list_messages`) has a Save all or a Renew button."""
    return any(action["label"] in (SAVE_LABEL, RENEW_LABEL) for action in messages[-1]["template"]["actions"])


def _remaining(result: dict, left: list[dict]) -> dict:
    """The OCR result with only the medicines still to handle: the paper's own fields stay, the first medicine is
    repeated at the top level as the OCR answer does, and the paper's first count of medicines is kept as
    `medicine_count` (a bag's date may block only a bag's one medicine, not the one left of several)."""
    medicines = [{key: value for key, value in med.items() if key != "medications"} for med in left]
    count = result.get("medicine_count")
    if not (isinstance(count, int) and not isinstance(count, bool) and count >= 1):
        count = len(scan_rules.medicines_of(result))
    return {**result, **medicines[0], "medications": medicines, "medicine_count": count}


async def handle_save(conn, data: str, sender: str, reply_token: str | None, received_at: datetime) -> str | None:
    """Save all, Renew, Change items or Discard all, pressed under the list. None when `data` is none of these
    postbacks (the caller passes it on to dose_confirmation); else the outcome it logged. Everything happens in one
    transaction under the draft's row lock (Save all and Renew also take the patient's press lock and lock the
    patient's medicines), so a press on a finished session, at once or later, changes nothing."""
    for action, verify in (("save", verify_save), ("renew", verify_renew), ("discard", verify_discard),
                           ("change", verify_change)):
        draft_id = verify(data)
        if draft_id is not None:
            break
    else:
        return None
    dedupe_key = f"line_photo:{draft_id}:{action}:{received_at.isoformat()}"
    failed_text = SAVE_FAILED_TEXT if action in ("save", "renew") else PRESS_FAILED_TEXT
    owner, messages = None, None
    try:
        async with conn.transaction():
            row = await conn.fetchrow(
                'SELECT d.*, u.line_id, u.user_active FROM line_photo_draft d JOIN "user" u USING (u_id) '
                "WHERE d.draft_id = $1 FOR UPDATE OF d", draft_id)
            if row is None or row["line_id"] != sender or not row["user_active"]:
                outcome, text = "refused", EXPIRED_TEXT
            else:
                owner = row["u_id"]
                if row["status"] == "saved":
                    outcome, text = "already", ALREADY_TEXT
                elif row["status"] == "discarded":
                    outcome, text = "gone", GONE_TEXT
                elif row["status"] != "pending" or row["expires_at"] <= datetime.now(timezone.utc):
                    outcome, text = "expired", EXPIRED_TEXT
                elif action == "change":   # nothing changes here: the patient is sent to the app
                    outcome, text, messages = "change", CHANGE_TEXT, change_messages(draft_id)
                elif action == "discard":   # the OCR result goes with it; the patient's medicines are not touched
                    await conn.execute(
                        "UPDATE line_photo_draft SET status = 'discarded', result = NULL WHERE draft_id = $1",
                        draft_id)
                    outcome, text = "discarded", DISCARDED_TEXT
                elif not consent_service.is_current(await consent_service.fetch_state(conn, owner), "core"):
                    outcome, text = "consent", CONSENT_TEXT
                else:
                    # One patient's presses run one after another (two photos of one bag pressed at once would
                    # otherwise both work from the same medicines). Released when the transaction ends.
                    await conn.execute("SELECT pg_advisory_xact_lock($1, $2)", PRESS_LOCK, owner)
                    result = row["result"]
                    result = json.loads(result) if isinstance(result, str) else result
                    today = memory.local_today().isoformat()
                    text, left = await _press_drafts(conn, owner, result, action, today)
                    if left:
                        # The session stays open for the ones left, and the draft keeps only those: a later press
                        # or the Scan page can then never save or renew the others a second time (a name match
                        # alone would miss a medicine the patient renamed or archived meanwhile).
                        kept = _remaining(result, left)
                        await conn.execute(
                            "UPDATE line_photo_draft SET result = $2::jsonb WHERE draft_id = $1",
                            draft_id, json.dumps(kept, ensure_ascii=False))
                        # The kinds may have changed since the list was sent: when a line left can be pressed for
                        # now, the list as it is after this press follows the answer, with its buttons.
                        fresh = list_messages(kept, today, await _active_medicines(conn, owner), draft_id,
                                              open_text=False)
                        if _pressable(fresh):
                            messages = [_text(text), *fresh]
                        outcome = "partial"
                    else:
                        await conn.execute(
                            "UPDATE line_photo_draft SET status = 'saved', saved_at = NOW() WHERE draft_id = $1",
                            draft_id)
                        outcome = "renewed" if action == "renew" else "saved"
                await _answer(conn, owner, sender, messages or [_text(text)], dedupe_key, reply_token,
                              received_at)
    except Exception as exc:   # rolled back: nothing of this press is stored. Logged by type only.
        log.warning("[LINE] photo save: failed (%s)", type(exc).__name__)
        if owner is None:
            await asyncio.to_thread(LineService.get_instance().reply_text, reply_token, sender, failed_text)
        else:
            async with conn.transaction():
                await _answer(conn, owner, sender, [_text(failed_text)], dedupe_key, reply_token, received_at)
            outbox.wake()
        return "failed"
    if owner is None:
        await asyncio.to_thread(LineService.get_instance().reply_text, reply_token, sender, text)
    else:
        outbox.wake()
    return _save_logged(outcome)
