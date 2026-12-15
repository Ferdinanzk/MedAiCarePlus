"""The 9 Dec 2026 demo booth for 小慈: one shared guest patient. For each visitor, staff type the name 小慈 should use
and take 3 face photos with the laptop's webcam; 小慈 then knows that visitor and calls them by that name.

It runs on the server laptop, outside the app: every change goes through the app's own routes, signed in as the guest
(email login), so the app itself is unchanged. Before the memory notes are wiped it waits until no chat of the guest
may still get post-chat work (GET /api/conversations/after-chat, the server's own rule), so one visitor's notes never
reach the next.

  python scripts/booth/booth.py setup      once: the guest account, its consents (memory on, the base memories),
                                           and 小慈 paired to it (the robot idle, someone next to it)
  python scripts/booth/booth.py serve      the booth page: http://localhost:8090 (localhost, so the webcam works)
  python scripts/booth/booth.py restore    after the demo: 小慈 paired back to account 1

The guest's sign-in is kept in C:/medcareai/notes/2026-12-09-demo/booth-guest.json (outside git).
"""
import base64
import json
import secrets
import socket
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import requests

APP = "http://localhost:8080"
ROBOT_HOST = "reachy-mini.local"
ROBOT_SETTINGS_PORT = 8042
PORT = 8090
CREDENTIALS = Path("C:/medcareai/notes/2026-12-09-demo/booth-guest.json")
PAGE = Path(__file__).with_name("booth.html")
GUEST_NAME = "訪客"
GUEST_LABEL = "booth-guest"
LANGUAGE = "zh-TW"
# Base memories every visitor's chats start with, put back at each new visitor and edited on the booth page (kept
# outside git). The user, 8 Dec 2026: "add it in memory that the person is vegetarian" (Tzu Chi volunteers), then
# "a basic memory for all chats ... like vegetarian, has a son who works in Kaohsiung".
BASE_MEMORY = Path("C:/medcareai/notes/2026-12-09-demo/booth-memory.json")
BASE_DEFAULT = [{"kind": "routine", "subject": "吃素", "text": "吃素，是素食者"},
                {"kind": "person", "subject": "兒子", "text": "有一個兒子在高雄工作"}]
MEMORY_KINDS = ("person", "like", "routine")   # the app's other kinds: name (the call name does that), event (dated)
CONSENT_KINDS = ("robot", "memory")   # granted in full for the guest; their scopes come from the server's status
AFTER_CHAT_WAIT_SECONDS = 60
HEARTBEAT_WAIT_SECONDS = 60
RESTORE_U_ID = 1


class BoothError(Exception):
    """A step that failed, in words for the staff (the app's own code in brackets)."""


class Guest:
    """The guest's session with the app: email login, signed in again when the 8-hour token runs out."""

    def __init__(self):
        saved = json.loads(CREDENTIALS.read_text(encoding="utf-8"))
        self.u_id, self.email, self.password = saved["u_id"], saved["email"], saved["password"]
        self._token = None
        self._lock = threading.Lock()

    def _login(self) -> str:
        answer = requests.post(f"{APP}/api/auth/email-login", json={"email": self.email, "password": self.password},
                               timeout=15)
        if answer.status_code != 200:
            raise BoothError(f"訪客帳號登入失敗 (guest login failed: {answer.status_code})")
        return answer.json()["token"]

    def call(self, method: str, path: str, **kwargs) -> requests.Response:
        with self._lock:
            if self._token is None:
                self._token = self._login()
            token = self._token
        answer = requests.request(method, f"{APP}{path}", headers={"Authorization": f"Bearer {token}"},
                                  timeout=kwargs.pop("timeout", 30), **kwargs)
        if answer.status_code == 401:   # the token ran out: once more with a fresh one
            with self._lock:
                self._token = self._login()
                token = self._token
            answer = requests.request(method, f"{APP}{path}", headers={"Authorization": f"Bearer {token}"},
                                      timeout=30, **kwargs)
        return answer


def detail(answer: requests.Response) -> str:
    try:
        body = answer.json()
    except ValueError:
        return answer.text[:200]
    if isinstance(body.get("detail"), list):   # FastAPI's own check of the request: a field empty or too long
        return "invalid_input"
    # The code first: the enrolment's 409 has both {"error": code, "detail": a sentence}; HTTPException only detail
    return str(body.get("error") or body.get("detail") or body)


def robot_address() -> str:
    """小慈's IPv4 address: reachy-mini.local also answers with an IPv6 link-local address that can time out."""
    return str(socket.getaddrinfo(ROBOT_HOST, ROBOT_SETTINGS_PORT, socket.AF_INET)[0][4][0])


def pending_after_chat(guest: "Guest") -> int:
    """How many of the guest's chats may still get post-chat work (summary, safety check, memory notes), by the
    server's own rule (after_chat.unfinished_for): a failed one with attempts left counts too (Codex review of 8 Dec
    2026: counting only 'pending' let a retry write the last visitor's notes after the wipe)."""
    answer = guest.call("GET", "/api/conversations/after-chat")
    if answer.status_code != 200:
        raise BoothError(f"讀不到對話整理的狀態 ({words(answer)})")
    return int(answer.json()["unfinished"])


# ---------------------------------------------------------------------------------------------------------- setup

def grant(session_call, kind: str) -> None:
    """Every scope of notice `kind`, granted at the current notice (its text, version and hash from the app)."""
    notice = requests.get(f"{APP}/api/legal/current", params={"kind": kind, "lang": LANGUAGE}, timeout=15).json()
    status = session_call("GET", "/api/consent/status").json()
    scopes = {scope: True for scope, item in status["scopes"].items() if item["kind"] == kind}
    answer = session_call("POST", "/api/consent", json={
        "kind": kind, "terms_version": notice["terms_version"], "language": notice["language"],
        "document_sha256": notice["sha256"], "scopes": scopes, "source": "settings"})
    if answer.status_code != 200:
        raise BoothError(f"consent {kind} refused: {answer.status_code} {detail(answer)}")
    print(f"consent {kind}: {', '.join(scopes)}")


def base_memories() -> list[dict]:
    if not BASE_MEMORY.exists():
        save_base(BASE_DEFAULT)
    return json.loads(BASE_MEMORY.read_text(encoding="utf-8"))


def save_base(notes: list[dict]) -> None:
    """Written whole, then swapped in: a read meanwhile sees the old file or the new one, never half of one."""
    BASE_MEMORY.parent.mkdir(parents=True, exist_ok=True)
    partial = BASE_MEMORY.with_suffix(".json.partial")
    partial.write_text(json.dumps(notes, ensure_ascii=False, indent=1), encoding="utf-8")
    partial.replace(BASE_MEMORY)


def set_base(kind: str, subject: str, text: str | None) -> None:
    """The base note for (kind, subject) set to `text`, or taken out with None."""
    notes = [note for note in base_memories() if (note["kind"], note["subject"]) != (kind, subject)]
    save_base(notes + ([{"kind": kind, "subject": subject, "text": text}] if text is not None else []))


def reset_memory(guest: Guest) -> None:
    """Every memory note of the guest deleted, then the base memories put back (patient-entered, as the app's own
    memory panel adds them)."""
    answer = guest.call("DELETE", "/api/memory", params={"confirm": "all"})
    if answer.status_code != 200:
        raise BoothError(f"清除記憶失敗 (memory wipe failed: {detail(answer)})")
    for note in base_memories():
        answer = guest.call("POST", "/api/memory", json=note)
        if answer.status_code != 200:
            raise BoothError(f"基本記憶「{note['text']}」沒有存好：{words(answer)}")


def memories(guest: Guest) -> dict:
    """What 小慈 remembers now (the app's memory list), each note marked when it is a base memory."""
    answer = guest.call("GET", "/api/memory")
    if answer.status_code != 200:
        raise BoothError(f"讀不到記憶 ({words(answer)})")
    base = {(note["kind"], note["subject"]) for note in base_memories()}
    body = answer.json()
    return {"enabled": body["enabled"],
            "items": [{"kind": item["kind"], "subject": item["subject"], "text": item["text"],
                       "source": item["source"], "base": (item["kind"], item["subject"]) in base}
                      for item in body["items"] if item["kind"] != "name"]}


def change_memory(guest: Guest, action: str, body: dict) -> str:
    """Add, edit or delete one note through the app's memory routes (the server then renews a running live chat:
    services/memory_refresh.py); `base` keeps it for every visitor. Returns what happened, in words."""
    kind, subject = body.get("kind"), (body.get("subject") or "").strip()
    if kind not in MEMORY_KINDS + (("event",) if action == "delete" else ()):   # a learned event can only go
        raise BoothError("記憶的種類不對")
    if action == "add":
        text = (body.get("text") or "").strip()
        answer = guest.call("POST", "/api/memory", json={"kind": kind, "text": text, "subject": subject or None})
        if answer.status_code != 200:
            raise BoothError(words(answer))
        saved = answer.json()
        if body.get("base"):
            set_base(saved["kind"], saved["subject"], saved["text"])
        return "已新增，小慈現在就記得了" + ("（每位訪客都記得）" if body.get("base") else "")
    where = {"kind": kind, "subject": subject}
    if action == "edit":
        text = (body.get("text") or "").strip()
        answer = guest.call("PATCH", "/api/memory/fact", params=where, json={"text": text})
        if answer.status_code != 200:
            raise BoothError(words(answer))
        set_base(kind, subject, answer.json()["text"] if body.get("base") else None)
        return "已更新，小慈現在就記得新的內容" + ("（每位訪客都記得）" if body.get("base") else "")
    if action == "delete":
        answer = guest.call("DELETE", "/api/memory/fact", params=where)
        if answer.status_code not in (200, 404):
            raise BoothError(words(answer))
        set_base(kind, subject, None)
        return "已刪除，小慈不會再提起這件事"
    raise BoothError("不明的動作")


def pair_robot(call, who: str) -> None:
    """A new robot key for the account `call` signs in as, written to 小慈's settings; then her heartbeat with it."""
    robot = robot_address()
    status = requests.get(f"http://{robot}:{ROBOT_SETTINGS_PORT}/api/status", timeout=10).json()
    if status.get("task_id") or status.get("slot_state"):
        raise BoothError("小慈正在忙 (a visit or chat is running): try again when she rests")
    answer = call("POST", "/api/reachy/pairing")
    if answer.status_code != 200:
        raise BoothError(f"pairing refused: {answer.status_code} {detail(answer)}")
    since = time.time()
    saved = requests.post(f"http://{robot}:{ROBOT_SETTINGS_PORT}/api/config",
                          json={"device_token": answer.json()["token"]}, timeout=20)
    if saved.status_code != 200:
        raise BoothError(f"小慈 did not take the new key: {saved.status_code} {saved.text[:200]}")
    while time.time() - since < HEARTBEAT_WAIT_SECONDS:
        state = call("GET", "/api/reachy/status").json()
        seen = state.get("last_seen_at")
        if state.get("online") and seen and seen > time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(since)):
            print(f"小慈 is paired to {who} and online (last heartbeat {seen})")
            return
        time.sleep(3)
    raise BoothError(f"小慈 has the new key but sent no heartbeat within {HEARTBEAT_WAIT_SECONDS} s")


def setup() -> None:
    if not CREDENTIALS.exists():
        notice = requests.get(f"{APP}/api/legal/current", params={"kind": "core", "lang": LANGUAGE}, timeout=15).json()
        email, password = f"{GUEST_LABEL}@medcare.local", secrets.token_urlsafe(18)
        answer = requests.post(f"{APP}/api/auth/register", timeout=30, json={
            "name": GUEST_NAME, "face_label": GUEST_LABEL, "email": email, "password": password,
            "consent": {"terms_version": notice["terms_version"], "language": notice["language"],
                        "document_sha256": notice["sha256"], "scopes": {"core": True}}})
        if answer.status_code != 200 or not answer.json().get("success"):
            raise BoothError(f"registration refused: {answer.status_code} {detail(answer)}")
        CREDENTIALS.parent.mkdir(parents=True, exist_ok=True)
        CREDENTIALS.write_text(json.dumps({"u_id": answer.json()["u_id"], "email": email, "password": password}),
                               encoding="utf-8")
        print(f"guest account {answer.json()['u_id']} made")
    guest = Guest()
    for kind in CONSENT_KINDS:
        grant(guest.call, kind)
    reset_memory(guest)
    print("memory: only the base memories (" + ", ".join(note["text"] for note in base_memories()) + ")")
    pair_robot(guest.call, f"the guest (account {guest.u_id})")


def restore() -> None:
    """小慈 back to account RESTORE_U_ID: a short-lived session made in the app container, then a new robot key."""
    made = subprocess.run(["docker", "exec", "medcareai2-app-1", "python", "-c",
                           "from app.services import session_tokens; "
                           f"print(session_tokens.dump({{'u_id': {RESTORE_U_ID}, 'name': 'booth-restore'}}))"],
                          capture_output=True, text=True, timeout=60)
    token = made.stdout.strip().splitlines()[-1] if made.returncode == 0 and made.stdout.strip() else None
    if not token:
        raise BoothError(f"no session for account {RESTORE_U_ID}: {made.stderr.strip()[:200]}")

    def call(method, path, **kwargs):
        return requests.request(method, f"{APP}{path}", headers={"Authorization": f"Bearer {token}"}, timeout=30,
                                **kwargs)
    pair_robot(call, f"account {RESTORE_U_ID}")


# ---------------------------------------------------------------------------------------------------------- the page

FACE_ERRORS = {"face_already_registered": "這張臉已經註冊在別的帳號（例如工作人員的帳號），不能當訪客：請換一位沒註冊過的人",
               "face_registered_without_account": "這張臉和舊的註冊太像，請重拍"}
APP_ERRORS = {"robot_not_paired": "小慈還沒配對到訪客帳號（先執行 setup）",
              "checkin_consent_required": "訪客帳號缺少聊天同意（先執行 setup）",
              "robot_consent_required": "訪客帳號缺少機器人同意（先執行 setup）",
              "slot_busy": "小慈正在進行另一個吃藥流程，請先結束或稍等",
              "chat_ending": "對話正在結束，請稍等再按",
              "patient_speaking": "訪客還在說話，請稍等再按",
              "medicine_in_progress": "吃藥流程進行中，請稍等再按",
              "no_chat_running": "目前沒有對話",
              "invalid_call_name": "這個名字不能用：請用 1 到 8 個中文字，或 20 個以內的英文字母（不可有數字或符號）",
              "invalid_fact": "這個記憶不能存：不能寫健康、藥物或照護的事，也不能空白",
              "invalid_input": "內容不對：不能空白，也不能太長",
              "memory_consent_required": "訪客帳號缺少記憶同意（先執行 setup）",
              "Fact not found": "找不到這個記憶（可能剛被刪掉了）",
              "no_open_confirmation": "沒有在等家人確認的藥",
              "already_answered": "家人已經確認過了"}


# The enrolment's own refusals start with these words and end with the photo's number (counted from 0)
PHOTO_ERRORS = {"No face detected in photo": "第 {n} 張照片找不到臉：請靠近鏡頭、正對鏡頭，光線亮一點再拍",
                "Face too small in photo": "第 {n} 張照片的臉太小：請靠近鏡頭再拍",
                "Two faces in photo": "第 {n} 張照片有兩個人：一次只拍一個人，後面的人請讓開"}


def words(answer: requests.Response) -> str:
    code = detail(answer)
    for start, text in PHOTO_ERRORS.items():
        if code.startswith(start):
            number = code[len(start):].strip()
            return text.format(n=int(number) + 1 if number.isdigit() else number)
    return APP_ERRORS.get(code) or FACE_ERRORS.get(code) or code


def end_running_chat(guest: Guest) -> str | None:
    """The running chat ended (the card's End conversation); None when none runs, else what happened."""
    chat = guest.call("GET", "/api/reachy/status").json().get("chat_id")
    if not chat:
        return None
    answer = guest.call("POST", "/api/reachy/checkin/end", json={"conversation_id": chat})
    if answer.status_code != 200 and detail(answer) != "no_chat_running":
        raise BoothError(f"上一段對話還不能結束：{words(answer)}")
    return "上一段對話已結束"


CLOSE_WAIT_SECONDS = 30


def wait_last_chat_closed(guest: Guest) -> None:
    """The guest's newest chat has ended in the app (ended_at), not only been told to end: a live chat's wrap-up
    stores its last turns and marks its after-chat work pending in the same step as ended_at, so only after it does
    the after-chat count see that work (Codex review of 8 Dec 2026: a reset in between let the old chat's notes
    land after the wipe)."""
    deadline = time.time() + CLOSE_WAIT_SECONDS
    while True:
        newest = chats(guest)[:1]
        if not newest or newest[0].get("ended_at"):
            return
        if time.time() > deadline:
            raise BoothError("上一段對話還在結束中，請等一下再按一次")
        time.sleep(1)


def new_visitor(guest: Guest, name: str, photos: list[bytes]) -> list[str]:
    """One visitor: the last chat ended and its after-chat work done, the memory notes wiped (the base memories
    back), the call name set, and the guest's face replaced by these 3 photos. The steps done, in words."""
    if len(photos) != 3:
        raise BoothError("需要 3 張照片")
    done = []
    ended = end_running_chat(guest)
    if ended:
        done.append(ended)
    wait_last_chat_closed(guest)
    waited = time.time()
    while pending_after_chat(guest) and time.time() - waited < AFTER_CHAT_WAIT_SECONDS:
        time.sleep(2)
    if pending_after_chat(guest):
        raise BoothError("上一位訪客的對話還在整理中，請一分鐘後再按一次")
    reset_memory(guest)
    done.append("上一位訪客的記憶已清除（保留基本記憶：" + "、".join(note["text"] for note in base_memories()) + "）")
    answer = guest.call("PATCH", "/api/reachy/settings", json={"call_name": name.strip()})
    if answer.status_code != 200:
        raise BoothError(words(answer))
    done.append(f"小慈會叫：{answer.json().get('call_name') or name.strip()}")
    files = [("photos", (f"face{i + 1}.jpg", photo, "image/jpeg")) for i, photo in enumerate(photos)]
    answer = guest.call("POST", "/api/face/enroll", files=files, timeout=60)
    if answer.status_code != 200:
        raise BoothError(f"臉部註冊失敗：{words(answer)}")
    done.append("臉部已註冊，小慈認得這位訪客了")
    return done


def waiting_doses(guest: Guest) -> list[dict]:
    """Today's doses waiting for family's answer, as the dashboard shows them (its Taken / Not taken buttons)."""
    answer = guest.call("GET", "/api/medications/today")
    rows = answer.json() if answer.status_code == 200 else []
    return [{"id": row["id"], "name": row["name"]} for row in rows if row.get("status") == "pending_confirmation"]


def state(guest: Guest) -> dict:
    status = guest.call("GET", "/api/reachy/status").json()
    task = status.get("last_task") or {}
    return {"paired": status.get("paired"), "online": status.get("online"), "call_name": status.get("call_name"),
            "chatting": bool(status.get("chat_id")), "task": task.get("status"),
            "robot_reachable": status.get("robot_reachable"), "waiting": waiting_doses(guest),
            "mic_muted": bool(status.get("mic_muted")), "mic_volume": status.get("mic_volume")}


def set_microphone(guest: Guest, muted: bool) -> str:
    """The app's own microphone switch (the Reachy card's, quick fixes 8 and 9): off has 小慈 set her microphone
    volume to 0, so she hears nobody; the server applies it on the robot at once, else at her next heartbeat."""
    answer = guest.call("PATCH", "/api/reachy/settings", json={"mic_muted": muted})
    if answer.status_code != 200:
        raise BoothError(words(answer))
    now = "已關閉，小慈聽不到聲音" if muted else "已打開，小慈又聽得到了"
    return f"麥克風{now}" + ("" if answer.json().get("mic_applied") else "（約 10 秒內生效）")


# Problems staff mark during a test (the user, 8 Dec 2026: "mark error with a little comment so you can read the logs
# at that time"): one line each in the always-on recorder's day folder (C:/medcareai/logs/record_logs.py), beside
# that moment's server and robot logs.
LOGS = Path("C:/medcareai/logs")
MARKS_FILE = "marks.jsonl"


def _robot_now() -> dict | str:
    """小慈's own status (her settings port), the fields that say what she was doing."""
    try:
        status = requests.get(f"http://{robot_address()}:{ROBOT_SETTINGS_PORT}/api/status", timeout=5).json()
    except Exception as error:
        return f"unreachable: {type(error).__name__}"
    return {key: status.get(key) for key in ("state", "detail", "slot_state", "task_id", "camera_fps")} | {
        "server": (status.get("server") or {}).get("state")}


def mark_problem(guest: Guest, comment: str, seen_at: str | None) -> str:
    """A problem marked on the booth: when it was seen (the moment the button was pressed), the comment, and what the
    app and 小慈 were doing, appended to that day's marks.jsonl."""
    comment = comment.strip()
    if not comment:
        raise BoothError("請寫一下發生了什麼事")
    saved = datetime.now(timezone.utc)
    try:
        seen = datetime.fromisoformat((seen_at or "").replace("Z", "+00:00"))
    except ValueError:
        seen = saved
    entry: dict = {"seen_at": seen.isoformat(timespec="milliseconds"), "saved_at": saved.isoformat(timespec="milliseconds"),
             "local": seen.astimezone().strftime("%Y-%m-%d %H:%M:%S"), "comment": comment[:500]}
    try:
        entry["app"] = state(guest)
        newest = chats(guest)[:1]
        entry["newest_chat"] = newest[0] if newest else None
    except Exception as error:
        entry["app"] = f"unreadable: {error}"
    entry["robot"] = _robot_now()
    folder = LOGS / seen.astimezone().date().isoformat()
    folder.mkdir(parents=True, exist_ok=True)
    with open(folder / MARKS_FILE, "a", encoding="utf-8") as out:
        out.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return f"已記下問題（{entry['local'][11:]}）：{comment}"


def todays_marks() -> list[dict]:
    path = LOGS / datetime.now().date().isoformat() / MARKS_FILE
    if not path.exists():
        return []
    marks = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return [{"local": mark["local"], "comment": mark["comment"]} for mark in marks[-20:]]


CHAT_LIST = 10   # the newest chats the booth offers to read back


def chats(guest: Guest) -> list[dict]:
    """The guest's newest chats (the app's conversation list): when, and the visitor's first words."""
    answer = guest.call("GET", "/api/conversations", params={"limit": CHAT_LIST})
    if answer.status_code != 200:
        raise BoothError(f"讀不到對話紀錄 ({words(answer)})")
    return [{key: item.get(key) for key in ("id", "started_at", "ended_at", "first_words")}
            for item in answer.json()["items"]]


def chat(guest: Guest, conversation_id: str) -> dict:
    """One chat's turns: who spoke, what was said, when."""
    answer = guest.call("GET", f"/api/conversations/{conversation_id}")
    if answer.status_code != 200:
        raise BoothError(f"讀不到這段對話 ({words(answer)})")
    body = answer.json()
    return {"id": body["id"], "started_at": body["started_at"], "ended_at": body["ended_at"],
            "turns": [{"role": turn["role"], "text": turn["text"], "at": turn["created_at"]} for turn in body["turns"]]}


ACTIONS = {"talk": ("POST", "/api/reachy/checkin", "小慈來了，會先找到訪客再聊天"),
           "dose": ("POST", "/api/reachy/demo-dose", "小慈來了，帶著示範藥")}


ALLOWED_ORIGINS = (f"http://localhost:{PORT}", f"http://127.0.0.1:{PORT}")
OPERATIONS = threading.Lock()


def serve() -> None:
    guest = Guest()

    class Handler(BaseHTTPRequestHandler):
        def _send(self, code: int, body: dict | bytes, kind: str = "application/json; charset=utf-8") -> None:
            data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, format, *args):   # one line per request without the photos
            sys.stderr.write("%s %s\n" % (time.strftime("%H:%M:%S"), format % args))

        def do_GET(self):
            if self.path == "/":
                self._send(200, PAGE.read_bytes(), "text/html; charset=utf-8")
            elif self.path in ("/state", "/chats", "/memory", "/marks") or self.path.startswith("/chat?"):
                try:
                    if self.path == "/state":
                        self._send(200, state(guest))
                    elif self.path == "/marks":
                        self._send(200, {"marks": todays_marks()})
                    elif self.path == "/memory":
                        self._send(200, memories(guest))
                    elif self.path == "/chats":
                        self._send(200, {"chats": chats(guest)})
                    else:
                        wanted = parse_qs(urlparse(self.path).query).get("id", [""])[0]
                        self._send(200, chat(guest, str(uuid.UUID(wanted))))
                except Exception as error:
                    self._send(200, {"error": str(error)})
            else:
                self._send(404, {"error": "not found"})

        def do_POST(self):
            # Only the booth page itself (Codex review of 8 Dec 2026): another site open in this browser cannot post
            # JSON here without a preflight this server never answers, and its Origin would show
            if (self.headers.get("Origin") not in (None, *ALLOWED_ORIGINS)
                    or not (self.headers.get("Content-Type") or "").startswith("application/json")):
                self._send(403, {"ok": False, "error": "forbidden"})
                return
            if self.path == "/mark":   # a problem mark never waits behind a registration
                self._post()
                return
            with OPERATIONS:   # every change to the guest or 小慈, one at a time (two clicks, two tabs)
                self._post()

        def _post(self):
            try:
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
                if self.path == "/visitor":
                    photos = [base64.b64decode(photo.split(",", 1)[-1]) for photo in body.get("photos", [])]
                    self._send(200, {"ok": True, "done": new_visitor(guest, str(body.get("name") or ""), photos)})
                elif self.path == "/end":
                    self._send(200, {"ok": True, "done": [end_running_chat(guest) or "目前沒有對話"]})
                elif self.path == "/mark":
                    self._send(200, {"ok": True, "done": [mark_problem(guest, str(body.get("comment") or ""),
                                                                     body.get("seen_at"))]})
                elif self.path == "/mic":
                    self._send(200, {"ok": True, "done": [set_microphone(guest, bool(body.get("muted")))]})
                elif self.path in ("/memory/add", "/memory/edit", "/memory/delete"):
                    self._send(200, {"ok": True, "done": [change_memory(guest, self.path.rsplit("/", 1)[1], body)]})
                elif self.path == "/confirm":   # family's answer, on the booth instead of LINE
                    said = {"taken": "家人確認：已經吃了", "not_taken": "家人確認：還沒吃，小慈會再提醒"}
                    if body.get("answer") not in said:
                        raise BoothError("確認的答案不對")
                    answer = guest.call("POST", f"/api/medications/intake/{int(body.get('id'))}/confirm",
                                        json={"answer": body["answer"]})
                    if answer.status_code != 200:
                        raise BoothError(words(answer))
                    result = answer.json()   # a refusal comes in a 200: nothing recorded (as the dashboard reads it)
                    if not result.get("intk_ids") and result.get("refused"):
                        raise BoothError("沒有記錄為已吃：用藥安全規則擋下了這次（例如和上一次吃藥隔太近）")
                    self._send(200, {"ok": True, "done": [said[body["answer"]]]})
                elif self.path == "/dose-end":
                    answer = guest.call("POST", "/api/reachy/demo-dose/end")
                    if answer.status_code != 200:
                        raise BoothError(words(answer))
                    ended = answer.json()
                    said = ("小慈停止示範吃藥，回去休息" if ended.get("robot_stopped")
                            else "示範吃藥已清除（小慈還沒開始這次吃藥）" if ended.get("cleared") else "目前沒有示範吃藥")
                    self._send(200, {"ok": True, "done": [said]})
                elif self.path in ("/talk", "/dose"):
                    method, path, said = ACTIONS[self.path[1:]]
                    answer = guest.call(method, path)
                    if answer.status_code != 200:
                        raise BoothError(words(answer))
                    self._send(200, {"ok": True, "done": [said]})
                else:
                    self._send(404, {"ok": False, "error": "not found"})
            except BoothError as error:
                self._send(200, {"ok": False, "error": str(error)})
            except Exception as error:   # the booth stays up; staff see what went wrong
                self._send(200, {"ok": False, "error": f"錯誤：{error!r}"})

    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    print(f"booth for guest account {guest.u_id}: http://localhost:{PORT}")
    server.serve_forever()


if __name__ == "__main__":
    command = sys.argv[1] if len(sys.argv) > 1 else ""
    if command not in ("setup", "serve", "restore"):
        print(__doc__)
        sys.exit(2)
    try:
        {"setup": setup, "serve": serve, "restore": restore}[command]()
    except BoothError as error:
        print(f"STOPPED: {error}")
        sys.exit(1)
