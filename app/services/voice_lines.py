"""Reachy's own lines around a live chat, rendered once in the live voice (17 Oct 2026, same-voice spec:
docs/superpowers/specs/2026-10-17-same-voice-design.md).

In a live check-in GPT-Live speaks in OpenAI's voice (marin) while Reachy's own lines (the check-in greeting, the
opening with the patient's name, the reminder lead-in, the repeat line, the help line, the rest and medicine lines,
the wind-down) came from the robot's Matcha voice, and the patient heard the jump at every one of them. Now the server
renders each of those lines once with the speech API (med_clips.render, the live voice connection's key, the live
voice itself), keeps it under MED_CLIP_DIR as the robot needs it (PCM16 mono 16 kHz WAV), serves it with its key
(GET /api/device/clips/line/{line_id}), and names the copy the robot should play beside the words it sends (`clip` on
the relay's `ready` and `say`). The robot (app 0.16.0) keeps a copy per line and plays it when its key matches; Matcha
stays the fallback for any line it has no copy of, and robot app 0.15.0 ignores all of this. Only while a live voice
target exists (ai_settings.live_target, the medicine prompts' gate); the chat's two per-patient lines also need the
patient's check-in consent, because they carry the call name. Since the quick fixes of 19 Oct 2026 (robot app 0.17.0)
every clip of the robot's dose flow is a line here too, and so are the dose flow's per-patient lines (DOSE_LINES),
which need only the robot's consent. Quick fixes 2 (same evening) add the three lines Reachy says after the camera's
intake event, by the detector's confidence (intake_low, intake_mid, intake_high), and meal_check, the question before
an after-meal dose at lunch or dinner (reachy_tasks.after_meal). Quick fixes 3 add meal_not_yet, what Reachy says when
the patient answers that they have not eaten yet, before it rests.
"""

import asyncio
import hashlib
import io
import logging
import math
import re
import wave
from dataclasses import dataclass
from pathlib import Path

from app import config
from app.database import get_pool
from app.services import ai_settings, consent_service, conversation, device_auth, med_clips, memory, reachy_tasks

log = logging.getLogger(__name__)

# The robot-owned lines (the robot's own Simplified constants are its Matcha fallback; these are the Traditional and
# English words the live voice says), then the server-owned ones, which are read from their own constants. Since the
# quick fixes of 19 Oct 2026 every clip of the robot's manifest (bridge/clips/manifest.json, its words copied here
# verbatim) is a fixed line too, plus the two lines of the wait for family's answer, so every line is in one voice;
# then the three lines after the camera's intake event (quick fixes 2: at most 40 %, 41-69 %, at least 70 %), and the
# wake call's answer (wake_ack, 16 Nov 2026).
FIXED_LINES = ("checkin_greeting", "repeat", "helpline", "rest", "medicine", "wind_down",
               "wake_greeting", "reminder", "searching", "waiting_for_patient", "waiting_for_tablet", "say_when_done",
               "med_prompt_generic", "already_taken", "confirm_with_caregiver", "help", "thanks", "ack", "thinking_1",
               "thinking_2", "thinking_3", "family_no_answer", "retry_limit", "intake_low", "intake_mid", "intake_high",
               "wake_ack", "medicine_invitation", "medicine_not_found",
               "react_haha", "react_hehe", "react_wow", "react_oh", "react_mm", "react_mmhm", "react_yes")
# They carry the call name: rendered per patient. The chat's lines need check-in consent; the dose flow's lines
# (DOSE_LINES) only the robot's consent, as every line of a dose task.
DOSE_LINES = ("not_patient", "dose_search", "family_not_taken", "family_taken", "meal_check", "meal_not_yet", "demo_patient_call")
PATIENT_LINES = ("opening", "reminder_lead") + DOSE_LINES
LINE_IDS = FIXED_LINES + PATIENT_LINES
LANGUAGES = ("zh-TW", "en")
LINE_TEXTS = {
    # Short listening reactions (1 Dec 2026), kept and served just like the other fixed lines.
    "react_haha": {"zh-TW": "哈哈", "en": "Ha ha."},
    "react_hehe": {"zh-TW": "呵呵", "en": "Hehe."},
    "react_wow": {"zh-TW": "哇", "en": "Wow."},
    "react_oh": {"zh-TW": "哦～", "en": "Oh."},
    "react_mm": {"zh-TW": "嗯", "en": "Mm."},
    "react_mmhm": {"zh-TW": "嗯嗯", "en": "Mm-hm."},
    "react_yes": {"zh-TW": "是啊", "en": "Yes."},
    "checkin_greeting": {"zh-TW": "您好！我來找您聊聊天。", "en": "Hello! I came to have a chat with you."},
    "rest": {"zh-TW": "我先休息一下，有需要再叫我喔。", "en": "I'll rest for a bit. Call me if you need anything."},
    "medicine": {"zh-TW": "該吃藥囉，我們等一下再聊。",
                 "en": "It's time for your medicine. Let's talk again in a little while."},
    "wind_down": {"zh-TW": "這次就到這裡，請多保重！", "en": "That's all for now. Take care!"},
    "wake_greeting": {"zh-TW": "您好！吃藥的時間到了。", "en": "Hello! It's time for your medicine."},
    "reminder": {"zh-TW": "提醒您，現在是吃藥的時間。", "en": "A gentle reminder: it's time for your medicine."},
    "searching": {"zh-TW": "我正在找您，請到我面前來。", "en": "I'm looking for you. Please come in front of me."},
    "waiting_for_patient": {
        "zh-TW": "我在等要吃藥的人，請他到我面前來。",
        "en": "I'm waiting for the person whose medicine this is. Please ask them to come to me."},
    "waiting_for_tablet": {"zh-TW": "我會等您在平板上完成。", "en": "I'll wait until you finish on the tablet."},
    "say_when_done": {"zh-TW": "吃完藥以後，請跟我說「我吃完了」。",
                      "en": "When you have taken it, please tell me: I'm finished."},
    "med_prompt_generic": {"zh-TW": "請現在吃下一種藥。", "en": "Please take your next medicine now."},
    "already_taken": {"zh-TW": "這次的藥您已經吃過了，做得很好！",
                      "en": "You've already taken these medicines. Well done!"},
    "confirm_with_caregiver": {
        "zh-TW": "我沒辦法確定您吃了沒，會請家人幫忙看看。請先別再吃一次喔。",
        "en": "I can't be sure you took it, so I'll ask your family to check. Please don't take it again for now."},
    "help": {"zh-TW": "需要幫忙嗎？準備好的時候，請在我面前吃藥。",
             "en": "Do you need help? When you're ready, please take your medicine in front of me."},
    "thanks": {"zh-TW": "謝謝您！", "en": "Thank you!"},
    "ack": {"zh-TW": "嗯", "en": "Mm-hm."},
    "thinking_1": {"zh-TW": "我再想一下喔。", "en": "Let me think a moment."},
    "thinking_2": {"zh-TW": "讓我想一想喔。", "en": "Let me think about that."},
    "thinking_3": {"zh-TW": "我想想看喔。", "en": "Let me think it over."},
    "family_no_answer": {"zh-TW": "家人還沒有回覆，請先不要再吃一次喔。",
                         "en": "Your family hasn't answered yet. Please don't take it again for now."},
    "retry_limit": {"zh-TW": "我請家人來幫忙您吃藥喔。", "en": "I'll ask your family to help you with your medicine."},
    "intake_low": {"zh-TW": "我沒辦法確認您有沒有吃藥，我請家人確認一下。",
                   "en": "I can't be sure whether you took your medicine, so I'll ask your family to check."},
    "intake_mid": {"zh-TW": "好，有看到了，我通知家人一下。", "en": "Okay, I saw that. I'll let your family know."},
    "intake_high": {"zh-TW": "太棒了！您把藥吃了，身體會越來越好的！",
                    "en": "Wonderful! You took your medicine. You'll keep getting better!"},
    # The wake call (services/wake.py): 小慈's answer when someone called its name, the opening of a wake chat
    "wake_ack": {"zh-TW": "我在，有什麼事嗎？", "en": "I'm here. What can I do for you?"},
    # Generic medicine-search speech is rendered at startup and safe to keep on
    # the robot without validating a patient name at the reminder deadline.
    "medicine_invitation": {
        "zh-TW": "請過來坐在我面前，讓鏡頭看見您的臉，我陪您吃藥。",
        "en": "Please come and sit in front of me so the camera can see your face. "
              "I'll help you take your medicine."},
    "medicine_not_found": {
        "zh-TW": "我現在還找不到您。請過來坐在我面前，讓鏡頭看見您的臉，我陪您吃藥。"
                 "我先休息一下，準備好了再叫小慈，我會起來繼續陪您吃藥。",
        "en": "I still can't find you. Please come and sit in front of me so the camera can see your face, "
              "and I'll help you take your medicine. I'll rest for now. When you're ready, call Xiao Ci "
              "and I'll wake up to continue helping you with your medicine."},
}
# The dose flow's per-patient lines: with the call name, and the form without one.
DOSE_TEXTS = {
    "not_patient": {
        "zh-TW": ("您不是{name}喔。請幫我叫{name}到我面前來吃藥。",
                  "您不是這次要吃藥的人喔。請幫我叫要吃藥的人到我面前來。"),
        "en": ("You're not {name}. Please ask {name} to come in front of me to take the medicine.",
               "You're not the person I'm looking for. Please ask them to come in front of me to take their medicine.")},
    "demo_patient_call": {
        "zh-TW": ("{name}，請過來坐在鏡頭前面，我陪您吃藥。", "請過來坐在鏡頭前面，我陪您吃藥。"),
        "en": ("{name}, please come and sit in front of the camera.",
               "Please come and sit in front of the camera.")},
    "dose_search": {
        "zh-TW": ("吃藥的時間到了，我來找{name}吃藥。", "吃藥的時間到了，我來找您吃藥。"),
        "en": ("It's time for your medicine. I've come to find {name}.",
               "It's time for your medicine. I've come to find you.")},
    "family_not_taken": {
        "zh-TW": ("{name}，家人說您這次的藥還沒有吃完喔，我們現在把它吃完吧。",
                  "家人說您這次的藥還沒有吃完喔，我們現在把它吃完吧。"),
        "en": ("{name}, your family says you haven't finished this medicine yet. Let's finish it now.",
               "Your family says you haven't finished this medicine yet. Let's finish it now.")},
    "family_taken": {
        "zh-TW": ("{name}，家人確認您已經吃藥了，拍拍手！您越來越健康了！", "家人確認您已經吃藥了，拍拍手！您越來越健康了！"),
        "en": ("{name}, your family confirmed you've taken your medicine. Well done! You're getting healthier every "
               "day!", "Your family confirmed you've taken your medicine. Well done! You're getting healthier every "
               "day!")},
    "meal_check": {
        "zh-TW": ("{name}，您有吃飯了嗎？", "您有吃飯了嗎？"),
        "en": ("{name}, have you eaten yet?", "Have you eaten yet?")},
    "meal_not_yet": {
        "zh-TW": ("{name}，這個藥要吃完飯後再吃喔。等您吃過飯，我再來陪您吃藥。", "這個藥要吃完飯後再吃喔。等您吃過飯，我再來陪您吃藥。"),
        "en": ("{name}, this medicine is taken after a meal. Once you've eaten, I'll come back to help you take it.",
               "This medicine is taken after a meal. Once you've eaten, I'll come back to help you take it.")},
}
# How the voice says a line (part of its key, so new wording re-renders): the help line calm and clear, the numbers
# one digit at a time; the 「嗯」 and the thinking phrases short and soft; every other line warm, calm and slow, in the
# spirit of the medicine prompt's instructions.
INSTRUCTIONS = {
    "react_haha": "A very short, soft, warm natural laugh with a friend. Gentle, never loud or exaggerated.",
    "react_hehe": "A very short, soft, warm chuckle with a friend. Gentle, never sarcastic or exaggerated.",
    "react_wow": "A very short, warmly and pleasantly surprised reaction. Soft, never startled or loud.",
    "react_oh": "A very short, gently interested oh, with a soft falling tone. Warm, never doubtful.",
    "react_mm": "A very short, soft, attentive hum of listening. Calm and caring, never cheerful or amused.",
    "react_mmhm": "A very short, soft, attentive mm-hm of listening. Warm and natural.",
    "react_yes": "A very short, gently agreeing yes to a friend. Warm, soft and natural.",
    "companion": ("A warm, calm companion robot talking with an older adult at home. Speak slowly, gently and "
                  "clearly, as to a friend, in the language the text is written in."),
    "helpline": ("A calm, steady companion robot telling an older adult at home where to get help right now. "
                 "Speak slowly and clearly, with warmth; read each phone number one digit at a time, with a short "
                 "pause between the digits."),
    "ack": ("A short, soft acknowledgement from a warm companion robot listening to an older adult: quiet and "
            "brief, in the language the text is written in."),
    "thinking": ("A warm companion robot thinking aloud for a moment while an older adult waits: gentle, at a "
                 "natural pace, in the language the text is written in."),
}
DIGITS = {"zh-TW": "零一二三四五六七八九",
          "en": ("zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine")}
_NUMBER = re.compile(r"\d{3,}")   # 119 and 1925 are read digit by digit; "24 小時" / "24 hours" stays a number
RATE = 16000                 # the robot's live player takes PCM16 mono 16 kHz; robot.play_clip takes it too
TRIM_LEVEL = 0.003           # about -50 dBFS of full scale: the deploy tool's threshold for Matcha's clips ...
TRIM_KEEP_SECONDS = 0.01     # ... which keeps 10 ms of the silence before the first sound
PAUSE_LEVEL = 120            # the robot's live player calls a 20 ms block with no sample above this quiet (ONSET_LEVEL)
PAUSE_MAX_SECONDS = 0.4      # ... and says `idle` after 0.6 s of quiet: no pause is that long (_shorten_pauses)
LINES_RETRY_MINUTES = 30     # the scheduler tries the fixed lines still missing again this often (voice_lines job)

_renders: dict[str, asyncio.Lock] = {}   # one lock per key, as med_clips: two requests never render the same line twice
_ahead: set = set()   # the background renders of the per-patient lines (render_ahead_for_patient), kept until done


def line_text(line_id: str, language: str, name: str | None = None) -> str | None:
    """The words of a line as the robot gets them (speech_text) and as the key is made: the robot-owned lines from
    LINE_TEXTS, the server-owned ones from their own constants (never copied), the per-patient ones with the call
    name. None for an unknown id."""
    lang = med_clips.language_of(language)
    if line_id in LINE_TEXTS:
        return LINE_TEXTS[line_id][lang]
    if line_id == "helpline":
        return conversation.HELPLINE[lang]
    from app.services import live_session   # here, not at the top: live_session imports this module (expected_clip)
    if line_id == "repeat":
        return live_session.REPEAT_LINES[lang]
    if line_id == "opening":
        return memory.opening_line(lang, name)
    if line_id == "reminder_lead":
        return (live_session.REMINDER_OPENING[lang].format(name=name) if name
                else live_session.REMINDER_OPENING_NONAME[lang])
    if line_id in DOSE_TEXTS:
        named, plain = DOSE_TEXTS[line_id][lang]
        return named.format(name=name) if name else plain
    return None


def instructions_for(line_id: str) -> str:
    if line_id in INSTRUCTIONS:
        return INSTRUCTIONS[line_id]
    return INSTRUCTIONS["thinking" if line_id.startswith("thinking_") else "companion"]


def speech_input(line_id: str, text: str, language: str) -> str:
    """What the speech API is given: the help line with its phone numbers written digit by digit (119 → 一一九,
    1925 → 一九二五; "one one nine" in English), so they are read as numbers to dial; every other line as written."""
    if line_id != "helpline":
        return text
    lang = med_clips.language_of(language)

    def spell(match):
        digits = [DIGITS[lang][int(digit)] for digit in match.group()]
        return "".join(digits) if lang == "zh-TW" else " ".join(digits)
    return _NUMBER.sub(spell, text)


def line_key(text: str, voice: str, instructions: str) -> str:
    """What a kept line depends on: the model, the voice, the instructions and the spoken words. A different formula
    from med_clips.clip_key on purpose: the medicine clips' keys must not change (the robot has them cached)."""
    return hashlib.sha256(f"{med_clips.MODEL}|{voice}|{instructions}|{text}".encode("utf-8")).hexdigest()[:20]


def key_for(line_id: str, text: str, language: str, voice: str) -> str:
    """The key of `text` said as line `line_id` by `voice` (the spoken form and the line's instructions included)."""
    return line_key(speech_input(line_id, text, language), voice, instructions_for(line_id))


def expected_clip(line_id: str, text: str, language: str) -> dict | None:
    """For the relay's `ready` and `say`: {"id", "key"} of the copy the robot should play for `text`, the very key
    the line route serves for it, without rendering anything; None without a live voice target (then nothing is
    sent and the robot says the words with its own voice), for an unknown line or no words."""
    target = ai_settings.live_target()
    if target is None or line_id not in LINE_IDS or not text:
        return None
    return {"id": line_id, "key": key_for(line_id, text, language, med_clips.voice_for(target))}


def to_robot_wav(wav_bytes: bytes) -> bytes:
    """The speech API's WAV (24 kHz mono in practice; any PCM16 rate or channel count) as the robot keeps it: PCM16
    mono 16 kHz, the leading silence trimmed to about 10 ms below about -50 dBFS, as the deploy tool trims Matcha's
    clips, so a kept line starts as promptly as a Matcha one, and every pause after it cut to PAUSE_MAX_SECONDS
    (_shorten_pauses). Raises ValueError for anything but 16-bit PCM (normalize_wav) and for a WAV with no sound at
    all: silence where Reachy spoke before is never kept."""
    import numpy as np
    from scipy.signal import resample_poly
    with wave.open(io.BytesIO(med_clips.normalize_wav(wav_bytes)), "rb") as wav:
        rate, channels = wav.getframerate(), wav.getnchannels()
        frames = wav.readframes(wav.getnframes())
    samples = np.frombuffer(frames, dtype="<i2").astype(np.float32) / 32768.0
    if channels > 1:
        samples = samples.reshape(-1, channels).mean(axis=1)
    if rate != RATE:
        g = math.gcd(RATE, rate)
        samples = resample_poly(samples, RATE // g, rate // g)
    loud = np.flatnonzero(np.abs(samples) > TRIM_LEVEL)
    if not len(loud):
        raise ValueError("the WAV holds no sound")
    samples = samples[max(0, int(loud[0]) - int(RATE * TRIM_KEEP_SECONDS)):]
    pcm = _shorten_pauses(np.clip(np.round(samples * 32768.0), -32768, 32767).astype("<i2"))
    out = io.BytesIO()
    with wave.open(out, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(RATE)
        wav.writeframes(pcm.tobytes())
    return out.getvalue()


def _shorten_pauses(pcm):
    """Every quiet stretch after the first sound (no sample above PAUSE_LEVEL), the one at the end included, cut to
    PAUSE_MAX_SECONDS. The robot's live player says `idle` after 0.6 s of quiet blocks. A robot build before the
    whole-branch review of 17 Oct 2026 (medcare-reachy-bridge 5f32461) said it even while its own line was still
    queued, and the server then sent what waits for that idle (the reminder after its lead-in) while the robot still
    dropped audio for that line, so the reminder was lost. App 0.16.0 waits for its own line to end; the cut is the
    second guard, and keeps a long pause from holding the reminder back. Only samples below about -48 dBFS are cut,
    so nothing that can be heard is lost."""
    import numpy as np
    keep = int(RATE * PAUSE_MAX_SECONDS)
    sound = np.flatnonzero(np.abs(pcm.astype(np.int32)) > PAUSE_LEVEL)
    bounds = np.append(sound, len(pcm))   # the stretch after the last sound ends where the line ends
    wanted = np.ones(len(pcm), dtype=bool)
    for at in np.flatnonzero(np.diff(bounds) - 1 > keep):
        wanted[bounds[at] + 1 + keep:bounds[at + 1]] = False
    return pcm[wanted]


def render_line(text: str, voice: str, api_key: str, instructions: str) -> bytes:
    """The speech API (med_clips.render: two tries of med_clips.TIMEOUT), then the robot's format. Blocking: callers
    run it with asyncio.to_thread. Raises on failure; the key is never logged."""
    return to_robot_wav(med_clips.render(text, voice, api_key, instructions))


def fixed_path(line_id: str, language: str, key: str) -> Path:
    return config.MED_CLIP_DIR / "lines" / language / f"{line_id}_{key}.wav"


def patient_path(u_id: int, line_id: str, key: str) -> Path:
    """Beside the patient's medicine clips (med_clips.clip_path), so they go with the patient's folder."""
    return config.MED_CLIP_DIR / str(int(u_id)) / f"line_{line_id}_{key}.wav"


@dataclass(frozen=True)
class Located:
    """One line as it is keyed and kept: the route compares If-None-Match with `key` before fetch() renders."""
    line_id: str
    language: str   # folded: zh-TW or en
    text: str       # the written words (the robot's speech_text); the spoken form is derived when rendering
    voice: str
    key: str
    path: Path


async def patient_name(u_id: int, dose_line: bool = False) -> tuple[bool, str | None]:
    """Whether the per-patient lines may be made, and the name Reachy calls the patient (memory.call_name: their
    memory 'name' entry while memory is on, else the Reachy card's call name, else the registered name). The chat's
    lines need the patient's check-in consent (the live chat's own gate); a dose line (DOSE_LINES) only the robot's
    consent (core and robot_camera, as device_auth.get_device), because it is said in a dose task."""
    state = await consent_service.get_state(u_id)
    if not (device_auth.robot_consent_current(state) if dose_line else reachy_tasks.checkin_allowed(state)):
        return False, None
    async with get_pool().acquire() as conn:
        return True, await memory.call_name(conn, u_id, memory.consent_current(state))


async def locate(u_id: int | None, line_id: str, language: str) -> Located | None:
    """The line's words, key and place, without rendering: None without a live voice target, for an unknown id
    (never a path lookup), or for a per-patient line without its consent (patient_name). `u_id` is read only for
    the per-patient lines."""
    target = ai_settings.live_target()
    if target is None or not target.api_key or line_id not in LINE_IDS:
        return None
    lang = med_clips.language_of(language)
    name = None
    if line_id in PATIENT_LINES:
        allowed, name = await patient_name(u_id, dose_line=line_id in DOSE_LINES)
        if not allowed:
            return None
    text = line_text(line_id, lang, name)
    voice = med_clips.voice_for(target)
    key = key_for(line_id, text, lang, voice)
    path = patient_path(u_id, line_id, key) if line_id in PATIENT_LINES else fixed_path(line_id, lang, key)
    return Located(line_id, lang, text, voice, key, path)


def _reason(error: Exception) -> str:
    """What the log says went wrong: the speech API's status when it answered (med_clips.render's RuntimeError),
    else the error's type. Never the words or the key."""
    text = str(error)
    return text if isinstance(error, RuntimeError) and text.startswith("speech API answered") else type(error).__name__


async def fetch(found: Located) -> tuple[bytes, str] | None:
    """(WAV bytes, key): the kept file, else rendered now (med_clips.TIMEOUT per try, one retry) and kept: `.part`
    then rename, under the key's lock, like med_clips.clip. None when the live target is gone meanwhile, the render
    failed or the line could not be kept or read (an OSError under MED_CLIP_DIR): one WARNING with the line id, the
    language and the HTTP status or error type, never the key or the words (the opening carries the patient's name;
    the error's own text holds the path, and so the key). No negative cache: the next request tries again."""
    lock = _renders.setdefault(found.key, asyncio.Lock())
    async with lock:
        try:   # is_file passes on a fault that is not "not found" (a permission or disk fault), as read_bytes does
            if found.path.is_file():
                return found.path.read_bytes(), found.key
        except OSError as error:
            log.warning("voice line %s (%s) could not be read (%s)", found.line_id, found.language,
                        type(error).__name__)
            return None
        target = ai_settings.live_target()
        if target is None or not target.api_key:
            return None
        try:
            found.path.parent.mkdir(parents=True, exist_ok=True)   # first: a folder that cannot be made costs no render
        except OSError as error:
            log.warning("voice line %s (%s) could not be kept (%s)", found.line_id, found.language,
                        type(error).__name__)
            return None
        try:
            data = await asyncio.to_thread(render_line, speech_input(found.line_id, found.text, found.language),
                                           found.voice, target.api_key, instructions_for(found.line_id))
        except Exception as error:
            log.warning("voice line %s (%s) could not be rendered (%s)", found.line_id, found.language, _reason(error))
            return None
        tmp = found.path.with_suffix(".part")
        try:
            tmp.write_bytes(data)
            tmp.replace(found.path)
        except OSError as error:
            log.warning("voice line %s (%s) could not be kept (%s)", found.line_id, found.language,
                        type(error).__name__)
            return None
        log.info("voice line %s (%s) rendered in the live voice (%d bytes)", found.line_id, found.language, len(data))
        return data, found.key


async def line(u_id: int | None, line_id: str, language: str) -> tuple[bytes, str] | None:
    """The line in the live voice, (WAV bytes, key), from disk or rendered now; None when it cannot be made (see
    locate and fetch)."""
    found = await locate(u_id, line_id, language)
    return None if found is None else await fetch(found)


# ── rendered ahead, never inside a robot's wait ──

async def render_fixed_ahead() -> list[str]:
    """Every fixed line in both languages, rendered when it is missing (startup_report's voice_lines stage, in the
    background after the live Check; the voice_lines scheduler job every LINES_RETRY_MINUTES). Each render runs in a
    worker thread (fetch). Returns the ids that could not be made, as "<line_id>/<language>"; [] without a live voice
    target (nothing to render)."""
    if ai_settings.live_target() is None:
        return []
    failed = []
    for line_id in FIXED_LINES:
        for language in LANGUAGES:
            if await line(None, line_id, language) is None:
                failed.append(f"{line_id}/{language}")
    return failed


async def retry_missing() -> None:
    """The scheduler's job: the fixed lines still missing (a render that failed at startup, the API down) are tried
    again while a live target exists; a line already kept costs one file check."""
    failed = await render_fixed_ahead()
    if failed:
        log.warning("voice lines: %d fixed lines are still missing in the live voice (%s); tried again in %d min",
                    len(failed), ", ".join(failed), LINES_RETRY_MINUTES)


def render_ahead_for_patient(u_id: int) -> asyncio.Task | None:
    """The per-patient lines (the opening, the reminder lead-in and the dose flow's lines, both languages) rendered
    now, in the background, when a task is queued for the patient (reachy_tasks.enqueue_reachy_task) and when the
    call name's inputs change (the Reachy card's call name, a memory 'name' entry, a consent change), so the next
    task finds them kept; a line its consent does not allow is skipped (locate). Nothing without a live voice target
    (None, at once); lines already kept cost one file check each."""
    if ai_settings.live_target() is None:
        return None
    task = asyncio.get_running_loop().create_task(_render_patient(u_id))
    _ahead.add(task)
    task.add_done_callback(_ahead.discard)
    return task


async def _render_patient(u_id: int) -> None:
    try:
        for line_id in PATIENT_LINES:
            for language in LANGUAGES:
                await line(u_id, line_id, language)
    except Exception as error:   # a render failure is already logged by fetch; this is the consent or name read
        log.warning("voice lines for patient %s: the render ahead failed (%s)", u_id, type(error).__name__)
