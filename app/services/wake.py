"""The wake call: 小慈 talks when someone says its name while nobody is in the camera's view (16 Nov 2026, test only).

The user's decisions of 16 Nov 2026: whoever wakes 小慈 by name gets the normal companion chat (full patient mode: the
call name, the memory notes, the tools; a visitor or a TV may hear personal things, accepted); the name is spotted on
the robot and its utterance reaches this server only after a hit, for confirmation; the robot does its normal wake-up
motion; no quiet hours. Two cases:

- idle (case B, `idle`): the robot app (robot side, a later version) runs the keyword spotter of services/side_talk.py
  (the same KEYWORDS and KWS_THRESHOLD) on the microphone it already reads while no task runs, and on a hit posts that
  utterance (PCM16 mono 16 kHz, MIN_SECONDS to MAX_SECONDS) to POST /api/device/wake (api_device.wake_call). This server
  confirms the name (confirm: SenseVoice here, off the event loop, never a cloud model; then attention.confirm_name,
  whose forms and sound are services/reachy_names.py) and queues a conversation-only check-in task whose detail says
  {"wake": true} (reachy_tasks.is_wake). The robot leases it at once and goes straight to the chat. keep() holds the
  utterance and SenseVoice's transcript of it for that task's chat (take(), once, within KEEP_SECONDS) when it carried
  words beyond the call (has_request) or screened as a risk, so the patient's request said with the name
  ("小慈，我跌倒了") reaches GPT-Live, or the text chat stores and judges it. confirm() also runs the keyword screen
  (conversation.screen) on the transcript: a risk is kept in the task's detail too ("wake_risk",
  reachy_tasks.wake_risk), so the chat that opens for it answers with the help line and alerts family even when the
  kept words are gone.
- in a paused chat (case A, `paused_chat`): a companion live chat paused with the patient out of view; a name that the
  chat's own listener confirmed (its transcript, never the spotter's hit alone) starts a GPT-Live stretch without a
  sighting (live_session.LiveRelay._wake_start).

Both go through one limiter per patient (limiter): at most one wake per WAKE_MIN_GAP_SECONDS, and WAKE_MAX_PER_HOUR
tries an hour. In the idle case a try that reached the name check counts toward the hourly cap whether it was confirmed
or not (a sound-alike costs a SenseVoice run), counted before SenseVoice runs (no await between the check and the
count), but only a wake starts the gap, so a TV's sound-alike never holds back the real call that follows it. In a
paused chat only a wake counts: the chat's listener transcribes every utterance anyway, so a sound-alike there costs
nothing more. Every try logs one INFO line (note): the case, the outcome, the spotter's word, the seconds of audio;
never the words or the audio. The patient's switch is "user".reachy_wake (the Reachy card's 「叫名字喚醒小慈」),
and nothing here runs without LIVE_VOICE_TEST (available), which APP_ENV=prod refuses.
"""

import collections
import logging
import re
import time

import numpy as np

from app import config
from app.database import get_pool
from app.services import ai_settings, attention, conversation, reachy_names, side_talk, visits

log = logging.getLogger(__name__)

RATE = side_talk.RATE
MIN_SECONDS = 0.3                  # the utterance the robot posts: at least this long ...
MAX_SECONDS = 15.0                 # ... and at most this long (a name and the request said with it)
MIN_BYTES = int(MIN_SECONDS * RATE) * 2   # PCM16: two bytes a sample
MAX_BYTES = int(MAX_SECONDS * RATE) * 2
WAKE_MIN_GAP_SECONDS = 30.0        # after a wake, no other for this long (the patient's; both cases)
WAKE_MAX_PER_HOUR = 10             # tries that reached the name check in the last hour, confirmed or not
HOUR_SECONDS = 3600.0
TRUSTED_SPOTTER_WORDS = ("小慈",)  # 30 Nov 2026: the robot's spotter hearing these confirms without the transcript
KEEP_SECONDS = 60.0                # the confirmed utterance waits this long for its chat (take); an answer for retries
TASK_SECONDS = visits.VISITS["wake_call"].useful * 60   # then it expires: the robot never wakes for a stale call
SWITCH_SQL = 'SELECT reachy_wake FROM "user" WHERE u_id = $1'   # the Reachy card's 「叫名字喚醒小慈」
# The spotter's words the robot may report (side_talk.KEYWORDS, after the @, each once: 小慈 has a line per tone):
# logged as they are, anything else as "?"
WORDS = tuple(dict.fromkeys(line.split("@", 1)[1] for line in side_talk.KEYWORDS.splitlines() if "@" in line))

# A call is the name (Reachy Mini too: 'Richi Min', 'Rachie many') with greetings and "are you there" around it, and
# a call that sounds like 小慈 at the utterance's start (attention.SOUND_CALL: the utterance was confirmed, so a bare
# 「小吃。」 is a call); anything else in the utterance is a request (has_request)
_CALL = re.compile(rf"(?:{reachy_names.ZH}|{reachy_names.RI_XI}|{reachy_names.EN_WORD})"
                   r"(?:\s*(?:minnie|mini|many|min)(?![a-z])|\s*迷你)?", re.IGNORECASE)
_CALL_ONLY = re.compile(r"你在嗎|你在吗|在不在|在嗎|在吗|你好|哈囉|哈啰|喂|嘿|欸|诶|啊|呀|嗯|喔|哦|"
                        r"(?<![a-z])(?:are you there|you there|hello|hey|hi|ok|okay)(?![a-z])", re.IGNORECASE)


def _now() -> float:
    return time.monotonic()


def available() -> bool:
    """Wake calls exist at all: the live voice test is on (config.LIVE_VOICE_TEST) and a live voice target is usable
    (ai_settings.live_target), as for every live chat."""
    return bool(config.LIVE_VOICE_TEST) and ai_settings.live_target() is not None


def models_ready() -> bool:
    """SenseVoice is loaded (side_talk.Models.loaded): never loads it, so the heartbeat never waits for it. main.py
    loads it at startup while LIVE_VOICE_TEST is on."""
    models = side_talk.Models.loaded()
    return models is not None and models.words


async def switch_on(u_id: int) -> bool:
    """The patient's switch ("user".reachy_wake, on by default). A read that fails is off (logged): fail closed."""
    try:
        async with get_pool().acquire() as conn:
            return (await conn.fetchval(SWITCH_SQL, u_id)) is True
    except Exception as exc:
        log.warning("wake calls off for patient %s: the switch could not be read (%s)", u_id, type(exc).__name__)
        return False


def word_label(word: str | None) -> str:
    """The spotter's word as the log may say it: one of WORDS, else "?" (never what a robot made up)."""
    return word if word in WORDS or word == TOUCH_WORD else "?"


# A pat on the head of a robot with touch sensors (Kebbi, 12 Dec 2026, the user's choice) wakes 小慈 as her name does:
# nothing was said, so there is nothing to confirm, no request and no risk. What confirm() would answer:
TOUCHED = {"confirmed": True, "request": False, "risk": None, "text": None, "seconds": 0.0, "ms": 0}
TOUCH_WORD = "touch"


def has_request(text: str) -> bool:
    """Whether a confirmed utterance holds words beyond the call itself (the name, Reachy Mini's 'mini', a greeting,
    「你在嗎」, "are you there"): those are what the patient needs, and the wake chat's first GPT-Live stretch starts from
    them at once. A call alone gets 小慈's 「我在，有什麼事嗎？」 and the patient's answer starts the stretch. A call that
    sounds like 小慈 at the start (attention.SOUND_CALL, read as Simplified; said twice, 「小次，小次」, as one match) is
    the name too."""
    rest = attention.SOUND_CALL.sub(" ", attention.simplified(text or "").strip(), count=1)
    rest = _CALL_ONLY.sub(" ", _CALL.sub(" ", rest))
    return re.search(r"[^\W_]", rest) is not None


async def confirm(pcm: bytes, models: side_talk.Models, word: str | None = None) -> dict:
    """Whether the utterance (PCM16 mono 16 kHz) names 小慈: SenseVoice's transcript on this server (side_talk
    .transcribe_one, off the event loop, on the listeners' one worker thread; never a cloud model), read by the confirm
    step (attention.confirm_name: the strict list, or, when the robot's spotter heard `word` 小慈, a call that sounds
    like it, 17 Nov 2026). {confirmed, request (has_request), risk, text, seconds, ms}: risk is the keyword screen
    (conversation.screen, on this server) of a confirmed transcript, self_harm, overdose or None; text is the
    transcript of a confirmed call, for keep() alone: never stored or logged."""
    samples = np.frombuffer(pcm[:len(pcm) - len(pcm) % 2], dtype="<i2").astype(np.float32) / 32768.0
    result = await side_talk.transcribe_one(models, samples)
    text = str(result.get("text") or "")
    # 30 Nov 2026, the user ("trust spotter"): 3 of 4 calls at 17:40 were not confirmed although the robot's spotter
    # heard 小慈, so its 小慈 alone confirms now; Reachy and 日希, which a TV says more often, still need the transcript.
    confirmed = attention.confirm_name(text, word) is not None or word in TRUSTED_SPOTTER_WORDS
    return {"confirmed": confirmed, "request": confirmed and has_request(text),
            "risk": conversation.screen(text) if confirmed else None, "text": text if confirmed else None,
            "seconds": round(len(pcm) / 2 / RATE, 2), "ms": result.get("ms")}


def detail(request_id: str | None, risk: str | None = None) -> dict:
    """The wake task's detail (reachy_tasks.is_wake reads `wake`, reachy_tasks.wake_risk `wake_risk`; reachy_tasks
    .set_status keeps these keys through the robot's own status details): the robot's request id, for a retried
    request (api_device.wake_call), and the keyword screen's risk of the words said with the name (only the kind:
    never the words)."""
    return {"wake": True, "wake_request_id": request_id, **({"wake_risk": risk} if risk else {})}


class Limiter:
    """Per patient (both cases): at most one wake per WAKE_MIN_GAP_SECONDS, and WAKE_MAX_PER_HOUR tries an hour.
    retry_after() before a try; record() it (confirmed: it woke 小慈) with no await in between, so requests at once
    never all pass a full hour; mark_woke() once a try recorded unconfirmed turns out to be a wake. In memory: a
    restart forgets it."""

    def __init__(self, clock=None):
        self.clock = clock or (lambda: _now())   # read at each call: tests move wake._now
        self._tries: dict[int, collections.deque] = {}
        self._woke: dict[int, float] = {}

    def _recent(self, u_id: int, now: float) -> collections.deque:
        tries = self._tries.setdefault(u_id, collections.deque())
        while tries and now - tries[0] >= HOUR_SECONDS:
            tries.popleft()
        return tries

    def retry_after(self, u_id: int) -> float | None:
        """None when a try may go ahead now; else the seconds until one may."""
        now = self.clock()
        waits = []
        woke = self._woke.get(u_id)
        if woke is not None and now - woke < WAKE_MIN_GAP_SECONDS:
            waits.append(WAKE_MIN_GAP_SECONDS - (now - woke))
        tries = self._recent(u_id, now)
        if len(tries) >= WAKE_MAX_PER_HOUR:
            waits.append(HOUR_SECONDS - (now - tries[0]))
        return max(waits) if waits else None

    def record(self, u_id: int, confirmed: bool) -> None:
        now = self.clock()
        self._recent(u_id, now).append(now)
        if confirmed:
            self._woke[u_id] = now

    def mark_woke(self, u_id: int) -> None:
        """The try already recorded woke 小慈: the gap starts now."""
        self._woke[u_id] = self.clock()


limiter = Limiter()

# The confirmed utterance and its transcript per wake task (keep, take) and the answer per request id (remember,
# recall), each with the time it was kept: in memory only, gone after KEEP_SECONDS
_kept: dict[str, tuple[float, int, bytes, str | None]] = {}
_answers: dict[tuple[int, str], tuple[float, dict]] = {}


def _purge(now: float) -> None:
    for store in (_kept, _answers):
        for key in [key for key, value in store.items() if now - value[0] > KEEP_SECONDS]:
            del store[key]


def keep(task_id: str, u_id: int, pcm: bytes, text: str | None = None) -> None:
    """Hold a wake task's utterance (PCM16) and SenseVoice's transcript of it for its chat, at most KEEP_SECONDS (in
    memory, never stored or logged)."""
    now = _now()
    _purge(now)
    _kept[str(task_id)] = (now, u_id, pcm, text)


def take(task_id: str | None, u_id: int) -> dict | None:
    """The wake task's utterance, once, and only for its own patient: {pcm, text}, the audio for a live chat's first
    stretch and the transcript for the text chat (and both chats' keyword screen); None after KEEP_SECONDS or without
    one."""
    _purge(_now())
    kept = _kept.get(str(task_id))
    if kept is None or kept[1] != u_id:
        return None
    del _kept[str(task_id)]
    return {"pcm": kept[2], "text": kept[3]}


def remember(u_id: int, request_id: str | None, answer: dict) -> None:
    """The answer a request id got (a task, or not_confirmed), so a retried request gets it again within
    KEEP_SECONDS instead of counting twice."""
    if request_id:
        now = _now()
        _purge(now)
        _answers[(u_id, request_id)] = (now, answer)


def recall(u_id: int, request_id: str | None) -> dict | None:
    if not request_id:
        return None
    _purge(_now())
    kept = _answers.get((u_id, request_id))
    return kept[1] if kept is not None else None


def note(u_id: int, case: str, outcome: str, *, word: str | None = None, seconds: float | None = None,
         ms: int | None = None, request: bool | None = None, risk: str | None = None) -> None:
    """The one INFO line of a wake try: the case (idle or paused_chat), the outcome (woke, not_confirmed, busy, ...),
    the spotter's word (word_label), the seconds of audio, SenseVoice's time, whether words came with the name, and
    the keyword screen's kind when they screened as a risk; never the words or the audio."""
    parts = [f"word {word_label(word)}"]
    if seconds is not None:
        parts.append(f"{seconds:.1f} s of audio")
    if ms is not None:
        parts.append(f"confirmed in {ms} ms")
    if request is not None:
        parts.append("with a request" if request else "the name alone")
    if risk is not None:
        parts.append(f"screens as {risk}")
    log.info("wake call (%s) for patient %s: %s (%s)", case, u_id, outcome, ", ".join(parts))
