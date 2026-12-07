"""Family look in through 小慈's camera when a dose is not taken: the pet cam merged into MedCareAI (15 Nov 2026).

The alert. When a dose is still not taken after config.FAMILY_CALL_AFTER_VISITS robot visits (a visit: a task holding
the dose that ended completed or not_found; reachy_tasks.set_status calls after_visit_soon), every verified family
contact gets one LINE message (kind family_call, through the outbox): the dose, how many times 小慈 reminded, the
latest check-in summary only for a contact with summary sharing on (family_contacts.share_summary; robot notice §6:
"daily check-in summaries only if you switch sharing on for that person") and never one of a chat 小慈 may have had
memory notes in (memory notice §3), and a private camera link: a random token (only its SHA-256 is kept,
family_call_link) that works for FAMILY_CALL_LINK_MINUTES. Without a robot that can take calls, the robot's camera and
microphone consent, or a public https address, the message goes without a link.

The camera. The link opens the pet cam page (routers/family_call.py); its WebSocket starts a viewing (run_family). The
robot is asked to come (a family_call task, reachy_tasks.enqueue_family_call) and connects on the device port
(run_robot). Its camera goes on at once: no ringing and no question (the user, 15 Nov 2026: a pet cam, not a phone
call), while 小慈 tells the patient who is looking in (LINES["watching"]), so no one is watched unaware. The robot's
camera and microphone go to the family member, their voice (hold to talk) to the robot's speaker, and they can turn
小慈's head gently (the robot keeps its own soft limits). The patient closes it by saying 關掉, 不要看, 掛掉 or 再見
(heard on this computer, in memory: services/side_talk.py, SenseVoice), the family member by closing the page; it ends
at FAMILY_CALL_MAX_MINUTES, or when the robot's camera or microphone consent goes. Nothing is stored but the link's
times and outcome; logs carry no words, audio or images.

Wire format. Family page (public port, /api/call/{token}/ws): out JSON {"t": "state", "state", "reason"?, "caller",
"patient"} with state connecting / connected / ended (busy and unavailable before it starts); in JSON {"t": "look",
"yaw", "pitch"} (each -1..1, repeated while held) and {"t": "hangup"}. Binary messages are one type byte, then the
payload: MIC (1) the robot's microphone, PCM16 mono 16 kHz, out; TALK (2) the family member's voice, the same format
and at most TALK_MAX_BYTES, in; VIDEO (3) one JPEG, out.
Robot (device port, /api/device/call; robot app 0.15.2): up {"type": "start", "task_id"} first, then binary MIC and
VIDEO messages as above and {"type": "end", "reason"} when it stops ({"type": "said"} after a line has played is not
needed here); down {"type": "announce", "speech_text", "clip"?} (a line it says), {"type": "connect"} (its camera
on), {"type": "look", "yaw", "pitch"}, {"type": "end", "speech_text"?, "clip"?} (its last line, or none) and the family
member's voice as raw binary PCM16. `clip` is the line's sentence clip in the live voice (services/speech_clips.py,
{"id": "speech", "key"}); robot app 0.18.0 says a line only from it (no Matcha), so without a live voice target the
lines are not said.
"""

import asyncio
import collections
import datetime
import hashlib
import json
import logging
import re
import secrets
import time
import uuid
from zoneinfo import ZoneInfo

from app import config
from app.database import get_pool
from app.services import (consent_service, conversation, dose_video, memory, outbox, reachy_tasks, side_talk,
                          speech_clips)

log = logging.getLogger(__name__)

KIND = "family_call"
FEATURE = "family_call"          # what a robot that can take calls announces in its heartbeat (robot app 0.15.2)
TOKEN_BYTES = 32                 # secrets.token_urlsafe(32): 43 characters
TOKEN_SHAPE = re.compile(r"^[A-Za-z0-9_-]{43}$")
VISIT_STATUSES = ("completed", "not_found")
SUMMARY_HOURS = 6                # the summary quoted is of a check-in that ended at most this long ago
RING_SECONDS = 120.0             # the robot must connect within this (it may be finishing a line; it long-polls tasks)
WATCH_SECONDS = 0.2
ACCESS_RECHECK_SECONDS = 10.0
LOOK_GAP_SECONDS = 0.05          # look messages go to the robot at most this often
TALK_MAX_BYTES = 16000           # 0.5 s of PCM16 at 16 kHz in one message (the pet cam's limit)
VIDEO_MAX_BYTES = 250_000
MIC, TALK, VIDEO = 1, 2, 3       # binary message types (the pet cam's MIC and TALK, and the video)
CALL_SCOPES = (*consent_service.ROBOT_SCOPES, "robot_microphone")

# The patient closing the camera, as SenseVoice writes it (Simplified; either script is folded to Simplified first).
HANG_UP = re.compile(r"关掉|关起来|不要看|别看|挂掉|挂了|挂断|再见|拜拜|掰掰|\bbye\b|goodbye", re.I)

LINES = {
    "watching": "{caller}透過我的鏡頭來看看您喔。",
    "patient_hangup": "好，我把鏡頭關掉囉。",
    "ended": "鏡頭關掉囉。",
}
ALERT = "⚠️ 用藥提醒：{name}的{med}（{time}）小慈已經提醒{visits}次，到現在還沒有吃。"
SUMMARY = "\n\n剛剛和小慈聊天的摘要：{summary}"
LINK = "\n\n點下面的連結，就能用小慈的鏡頭看看{name}，也可以透過小慈跟{name}說話、提醒吃藥（{minutes} 分鐘內有效）：\n{url}"
NO_LINK = "\n\n請直接關心{name}。"

VISITS_SQL = ("SELECT COUNT(*) FROM reachy_task WHERE u_id = $1 AND $2 = ANY(intk_ids) "
              "AND status IN ('completed','not_found') AND reason NOT IN ('checkin','family_call')")
CONTACTS_SQL = ("SELECT id, name, line_id, share_summary FROM family_contacts WHERE u_id = $1 "
                "AND verified = TRUE AND line_id IS NOT NULL AND relationship IS DISTINCT FROM 'user' ORDER BY id")
LINK_SQL = ("SELECT l.link_id, l.u_id, l.contact_id, l.intk_id, l.expires_at, c.name AS contact_name, "
            "u.name AS patient_name FROM family_call_link l JOIN family_contacts c ON c.id = l.contact_id "
            'JOIN "user" u ON u.u_id = l.u_id WHERE l.token_sha256 = $1 AND l.expires_at > NOW() '
            "AND c.verified = TRUE AND c.line_id IS NOT NULL AND c.relationship IS DISTINCT FROM 'user'")

_background: set = set()
calls: dict = {}                  # u_id -> the Call running for that patient (one at a time)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def _simplified(text: str) -> str:
    try:
        from zhconv import convert

        return convert(text or "", "zh-cn")
    except Exception:
        return text or ""


def hangs_up(text: str) -> bool:
    return HANG_UP.search(_simplified(text)) is not None


def caller_words(link: dict) -> str:
    """Who is calling, as 小慈 says it: 您的家人小美, the contact's name (family_contacts.relationship holds only the
    role code 'family' or 'user', never a word like 女兒), or 您的家人 without one."""
    return "您的家人" + (link.get("contact_name") or "").strip()


def _local_time(when) -> str:
    if when is None:
        return ""
    if when.tzinfo is None:
        when = when.replace(tzinfo=datetime.timezone.utc)
    return when.astimezone(ZoneInfo(config.MEDCARE_TIMEZONE)).strftime("%H:%M")


def _detail(value) -> dict:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return {}
    return value if isinstance(value, dict) else {}


# ── the alert ──────────────────────────────────────────────────────────────────────────────────────────────────────

def after_visit_soon(u_id: int, intk_ids: list[int]) -> None:
    """A robot visit for these doses ended (reachy_tasks.set_status): check them after the commit, in the background
    (the public address may need a network look-up, never inside the status transaction). Off without FAMILY_CALL."""
    if not config.FAMILY_CALL or not intk_ids:
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    task = loop.create_task(_after_visit(u_id, list(intk_ids)))
    _background.add(task)
    task.add_done_callback(_background.discard)


async def _after_visit(u_id: int, intk_ids: list[int]) -> None:
    try:
        base = await dose_video.public_base_url()
        async with get_pool().acquire() as conn, conn.transaction():
            await check_doses(conn, u_id, intk_ids, base)
    except Exception:
        log.exception("family call: checking the doses of patient %s after a visit failed", u_id)


async def check_doses(conn, u_id: int, intk_ids: list[int], base: str | None) -> int:
    """Alert family for each of these doses still not taken after FAMILY_CALL_AFTER_VISITS visits, once per dose.
    Returns the messages queued."""
    queued = 0
    for intk_id in intk_ids:
        dose = await conn.fetchrow(
            "SELECT i.intk_id, i.intake_stats, i.intake_time_stamp, m.med_name FROM intake i "
            "JOIN medication m ON m.med_id = i.med_id WHERE i.intk_id = $1 AND i.u_id = $2", intk_id, u_id)
        if dose is None or dose["intake_stats"] not in ("pending", "missed"):
            continue
        visits = int(await conn.fetchval(VISITS_SQL, u_id, intk_id) or 0)
        if visits < config.FAMILY_CALL_AFTER_VISITS:
            continue
        if await conn.fetchval("SELECT EXISTS (SELECT 1 FROM notification_outbox WHERE u_id = $1 AND kind = $2 "
                               "AND dedupe_key LIKE $3)", u_id, KIND, f"{KIND}:{intk_id}:%"):
            continue   # once per dose
        queued += await alert(conn, u_id, dict(dose), visits, base)
    return queued


async def can_call(conn, u_id: int) -> bool:
    """A call may start: a paired robot that announced FEATURE in its last heartbeat, and the patient's core, robot
    camera and robot microphone consent current."""
    row = await conn.fetchrow("SELECT status_detail FROM reachy_device WHERE u_id = $1 AND revoked_at IS NULL", u_id)
    if row is None or FEATURE not in (_detail(row["status_detail"]).get("features") or []):
        return False
    state = await consent_service.fetch_state(conn, u_id)
    return all(consent_service.is_current(state, scope) for scope in CALL_SCOPES)


async def shareable_summary(conn, u_id: int) -> str | None:
    """The latest check-in summary family may see: of a chat that ended within SUMMARY_HOURS, not flagged, with no
    follow-up of a memory note and no memory notes it could have had (after_chat's rule for quoting a summary)."""
    from app.services.after_chat import _memory_was_on   # the same test the summary alert uses

    row = await conn.fetchrow(
        "SELECT summary, followup_memory_id, started_at FROM conversation WHERE u_id = $1 AND summary IS NOT NULL "
        "AND NOT risk_flag AND ended_at > NOW() - make_interval(hours => $2) ORDER BY ended_at DESC LIMIT 1",
        u_id, SUMMARY_HOURS)
    if row is None or row["followup_memory_id"] is not None:
        return None
    state = await consent_service.fetch_state(conn, u_id)
    if _memory_was_on(state, row["started_at"]) and await memory.current_facts(conn, u_id):
        return None
    return row["summary"]


async def alert(conn, u_id: int, dose: dict, visits: int, base: str | None) -> int:
    """One message per verified family contact (module docstring); returns how many were queued."""
    contacts = await conn.fetch(CONTACTS_SQL, u_id)
    if not contacts:
        return 0
    name = await conn.fetchval('SELECT name FROM "user" WHERE u_id = $1', u_id) or "長輩"
    callable_ = base is not None and await can_call(conn, u_id)
    summary = await shareable_summary(conn, u_id) if any(c["share_summary"] for c in contacts) else None
    queued = 0
    for contact in contacts:
        text = ALERT.format(name=name, med=dose["med_name"], time=_local_time(dose["intake_time_stamp"]), visits=visits)
        if summary and contact["share_summary"]:
            text += SUMMARY.format(summary=summary)
        if callable_:
            token = secrets.token_urlsafe(TOKEN_BYTES)
            await conn.execute(
                "INSERT INTO family_call_link (link_id, u_id, contact_id, intk_id, token_sha256, expires_at) "
                "VALUES ($1::uuid, $2, $3, $4, $5, NOW() + make_interval(mins => $6))",
                str(uuid.uuid4()), u_id, contact["id"], dose["intk_id"], token_hash(token),
                config.FAMILY_CALL_LINK_MINUTES)
            text += LINK.format(name=name, minutes=config.FAMILY_CALL_LINK_MINUTES, url=f"{base}/call/{token}?openExternalBrowser=1")
        else:
            text += NO_LINK.format(name=name)
        queued += await outbox.enqueue(conn, u_id=u_id, recipient_line_id=contact["line_id"], kind=KIND, priority=0,
                                       messages=[{"type": "text", "text": text}],
                                       dedupe_key=f"{KIND}:{dose['intk_id']}:{contact['id']}",
                                       recipient_contact_id=contact["id"])
    log.info("family call alert: dose %s of patient %s after %d visits, %d message(s), link %s, summary %s",
             dose["intk_id"], u_id, visits, queued, "yes" if callable_ else "no", "yes" if summary else "no")
    return queued


# ── the call ───────────────────────────────────────────────────────────────────────────────────────────────────────

async def open_link(token: str) -> dict | None:
    """The live link of a token (not expired, its contact still verified), else None. Off without FAMILY_CALL."""
    if not config.FAMILY_CALL or not TOKEN_SHAPE.match(token or ""):
        return None
    async with get_pool().acquire() as conn:
        row = await conn.fetchrow(LINK_SQL, token_hash(token))
        if row is not None:
            await conn.execute("UPDATE family_call_link SET opened_at = COALESCE(opened_at, NOW()) "
                               "WHERE link_id = $1::uuid", str(row["link_id"]))
    return dict(row) if row is not None else None


async def _receive(side, over: asyncio.Event):
    """The next message of one side, or None once it is gone or the call is over."""
    receiving = asyncio.ensure_future(side.receive())
    waiting = asyncio.ensure_future(over.wait())
    try:
        done, _ = await asyncio.wait({receiving, waiting}, return_when=asyncio.FIRST_COMPLETED)
    finally:
        waiting.cancel()
    if receiving in done:
        return receiving.result()
    receiving.cancel()
    return None


class Call:
    """One viewing (module docstring). `family` and `robot` are WebSocket adapters (live_session.WebSocketRobot's
    shape: receive, send_json, send_bytes, close); `listener` the server's own listener for the patient closing it
    (side_talk.SideTalk, or None: then only the family member, the time limit or consent end it)."""

    def __init__(self, link: dict, family, *, clock=time.monotonic, listener=None, access=None):
        self.link, self.family, self.clock, self.listener = link, family, clock, listener
        self.u_id = link["u_id"]
        self.caller = caller_words(link)
        self.access = access or _access_current
        self.state = "connecting"
        self.reason: str | None = None
        self.robot = None
        self.task_id: str | None = None
        self.started_at = clock()
        self.connected_at: float | None = None
        self.checked_at = self.started_at
        self.look_at = float("-inf")
        self.over = asyncio.Event()
        self.counts = collections.Counter()

    async def family_state(self, state: str, reason: str | None = None) -> None:
        await self.family.send_json({"t": "state", "state": state, "reason": reason, "caller": self.caller,
                                     "patient": self.link.get("patient_name")})

    def line(self, line: str) -> dict:
        """One of 小慈's lines for the robot: its words (Simplified, as the robot's voice reads them) and its clip in the
        live voice (services/speech_clips.py, rendered from now on), without which robot app 0.18.0 says nothing (no
        Matcha); no clip without a live voice target."""
        message = {"speech_text": conversation.speech_text(line, "zh-TW")}
        clip = speech_clips.issue(self.u_id, line, "zh-TW")
        if clip is not None:
            message["clip"] = clip
        return message

    def warm(self) -> None:
        """Start rendering 小慈's lines in the live voice while the robot comes, so each is ready when it is said
        (the clips are shared by their words; a later issue of the same words gets a new key, rendered already)."""
        for line in (LINES["watching"].format(caller=self.caller), LINES["patient_hangup"], LINES["ended"]):
            speech_clips.issue(self.u_id, line, "zh-TW")

    async def attach_robot(self, robot) -> None:
        """The robot came: its camera goes on at once, and 小慈 tells the patient who is looking in."""
        if self.over.is_set():
            return
        self.robot, self.state, self.connected_at = robot, "connected", self.clock()
        await robot.send_json({"type": "announce", **self.line(LINES["watching"].format(caller=self.caller))})
        await robot.send_json({"type": "connect"})
        log.info("family call of patient %s: connected", self.u_id)
        await self.family_state("connected")

    async def finish(self, reason: str, line: str | None = None) -> None:
        """End the call once: the robot says its last line (if any) and stops, the family page is told, the link keeps
        the outcome, a robot task that never started is cancelled."""
        if self.over.is_set():
            return
        self.over.set()
        connected = self.connected_at is not None
        self.state, self.reason = "ended", reason
        if self.listener is not None:
            self.listener.close()
        if self.robot is not None:
            end = {"type": "end"}
            if line:
                end.update(self.line(line.format(caller=self.caller)))
            await self.robot.send_json(end)
        await self.family_state(self.state, reason)
        if calls.get(self.u_id) is self:
            del calls[self.u_id]
        seconds = None if not connected else round(self.clock() - self.connected_at)
        log.info("family call of patient %s ended: %s (connected %s s; %d video frames, %d talk messages)",
                 self.u_id, reason, seconds, self.counts["video"], self.counts["talk"])
        try:
            async with get_pool().acquire() as conn:
                await conn.execute("UPDATE family_call_link SET outcome = $2 WHERE link_id = $1::uuid",
                                   str(self.link["link_id"]), reason[:30])
                if self.task_id is not None and self.robot is None:
                    await conn.execute(
                        "UPDATE reachy_task SET status = 'aborted', finished_at = NOW(), detail = COALESCE(detail, "
                        "'{}'::jsonb) || jsonb_build_object('reason', $2::text) WHERE task_id = $1::uuid "
                        "AND status = 'queued'", self.task_id, f"family_call_{reason}"[:60])
        except Exception:
            log.exception("family call of patient %s: storing its end failed", self.u_id)

    async def on_robot_bytes(self, data: bytes) -> None:
        if not data:
            return
        kind, payload = data[0], data[1:]
        if kind == MIC:
            if self.listener is not None:
                self.listener.feed(payload, self.clock(), echo=False, side=True)
            if self.state == "connected":
                await self.family.send_bytes(data)
        elif kind == VIDEO and self.state == "connected" and 0 < len(payload) <= VIDEO_MAX_BYTES:
            self.counts["video"] += 1
            await self.family.send_bytes(data)

    async def on_family(self, message) -> None:
        if isinstance(message, (bytes, bytearray)):
            data = bytes(message)
            if (self.state == "connected" and len(data) > 2 and data[0] == TALK and len(data) - 1 <= TALK_MAX_BYTES
                    and (len(data) - 1) % 2 == 0):
                self.counts["talk"] += 1
                await self.robot.send_bytes(data[1:])
        elif isinstance(message, dict):
            kind = message.get("t")
            if kind == "hangup":
                await self.finish("family_hangup", LINES["ended"])
            elif kind == "look" and self.state == "connected":
                now = self.clock()
                if now - self.look_at >= LOOK_GAP_SECONDS:
                    self.look_at = now
                    await self.robot.send_json({"type": "look", "yaw": _axis(message.get("yaw")),
                                                "pitch": _axis(message.get("pitch"))})

    async def tick(self) -> None:
        """The patient closing it and the timers (watch)."""
        now = self.clock()
        if self.listener is not None:
            for event in self.listener.poll():
                if (event.get("kind") == "segment" and self.state == "connected"
                        and hangs_up(str(event.get("text") or ""))):
                    await self.finish("patient_hangup", LINES["patient_hangup"])
                    return
        if self.state == "connecting" and now - self.started_at >= RING_SECONDS:
            await self.finish("no_robot")
        elif self.state == "connected" and now - self.connected_at >= config.FAMILY_CALL_MAX_MINUTES * 60:
            await self.finish("max_length", LINES["ended"])
        if not self.over.is_set() and now - self.checked_at >= ACCESS_RECHECK_SECONDS:
            self.checked_at = now
            if not await self.access(self.u_id):
                await self.finish("access_withdrawn", LINES["ended"])

    async def watch(self) -> None:
        while not self.over.is_set():
            await asyncio.sleep(WATCH_SECONDS)
            try:
                await self.tick()
            except Exception:
                log.exception("family call of patient %s: its timers failed", self.u_id)
                await self.finish("error", LINES["ended"])


def _axis(value) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value:
        return 0.0
    return max(-1.0, min(1.0, float(value)))


async def _access_current(u_id: int) -> bool:
    try:
        async with get_pool().acquire() as conn:
            return await can_call(conn, u_id)
    except Exception:
        log.warning("family call of patient %s: the access re-check failed", u_id)
        return True   # one failed read never cuts a call; consent withdrawal also stops the robot (stop_all)


async def _new_listener():
    try:
        return await asyncio.to_thread(side_talk.SideTalk.create)
    except Exception:
        log.exception("family call: the listener did not start; the patient cannot close the camera by voice")
        return None


async def run_family(family, link: dict, *, listener_factory=_new_listener, access=None, clock=time.monotonic) -> None:
    """The family member's side of a call, from their page's WebSocket (accepted) to the end."""
    u_id = link["u_id"]
    caller = caller_words(link)
    if u_id in calls:
        await family.send_json({"t": "state", "state": "busy", "caller": caller, "patient": link.get("patient_name")})
        await family.close(4409)
        return
    async with get_pool().acquire() as conn:
        allowed = await can_call(conn, u_id)
    if not allowed or u_id in calls:
        await family.send_json({"t": "state", "state": "unavailable", "caller": caller,
                                "patient": link.get("patient_name")})
        await family.close(4403)
        return
    call = Call(link, family, listener=None, access=access, clock=clock)
    calls[u_id] = call   # no await since the check: no second call slips in
    try:
        call.warm()
        call.listener = await listener_factory()
        async with get_pool().acquire() as conn, conn.transaction():
            await conn.execute("UPDATE family_call_link SET called_at = NOW() WHERE link_id = $1::uuid",
                               str(link["link_id"]))
            call.task_id = await reachy_tasks.enqueue_family_call(
                conn, u_id, {"link_id": str(link["link_id"]), "caller": caller}, RING_SECONDS)
        if call.task_id is None:
            await call.finish("no_robot")
            return
        log.info("family call of patient %s: connecting (task %s)", u_id, call.task_id)
        await call.family_state("connecting")
        watcher = asyncio.create_task(call.watch())
        try:
            while not call.over.is_set():
                message = await _receive(family, call.over)
                if message is None:
                    await call.finish("family_left", LINES["ended"])
                    break
                await call.on_family(message)
        finally:
            watcher.cancel()
            await asyncio.gather(watcher, return_exceptions=True)
    finally:
        await call.finish("family_left", LINES["ended"])
        await family.close()


async def run_robot(robot, device: dict) -> None:
    """The robot's side of a call, from its device WebSocket (accepted): it names its family_call task first."""
    try:
        start = await asyncio.wait_for(robot.receive(), 10.0)
    except asyncio.TimeoutError:
        start = None
    call = calls.get(device["u_id"])
    if (not isinstance(start, dict) or start.get("type") != "start" or call is None or call.over.is_set()
            or call.robot is not None or call.task_id != str(start.get("task_id"))):
        await robot.send_json({"type": "end", "reason": "no_call"})
        await robot.close()
        return
    await call.attach_robot(robot)
    try:
        while not call.over.is_set():
            message = await _receive(robot, call.over)
            if message is None:
                await call.finish("robot_left")
                break
            if isinstance(message, (bytes, bytearray)):
                await call.on_robot_bytes(bytes(message))
            elif isinstance(message, dict) and message.get("type") == "end":
                await call.finish(f"robot_{str(message.get('reason') or 'end')[:20]}")
    finally:
        await call.finish("robot_left")
        await robot.close()
