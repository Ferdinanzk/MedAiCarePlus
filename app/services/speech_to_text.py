"""Speech-to-text for the robot's 「我吃完了」 listener (quick fixes 2 of 19 Oct 2026, robot app 0.17.0).

The robot's done-mode listener (bridge voice.DoneListener) heard the patient's claim with its local Whisper, which
missed it. Now it sends each segment's audio (raw PCM16 mono 16 kHz) to POST /api/device/stt first; the server sends
it as a WAV to OpenAI's transcription endpoint (STT_MODEL, one try, TOTAL_STT_SECONDS for the whole call) with the
live voice connection's key, and answers the transcript. With no usable transcript a failure is a 502 (one WARNING),
no cloud STT a 404, and the robot then uses its local Whisper as before. The claim decision stays on the robot.

(1 Dec 2026) OpenAI starts immediately alongside SenseVoice already loaded for the attention gate, without loading
models on demand. Local decoding gets at most LOCAL_STT_SECONDS; a local done phrase returns immediately without
waiting for OpenAI. Otherwise the cloud answer is used when it arrives, with local text as fallback on failure or
the overall TOTAL_STT_SECONDS deadline. A cloud request already running in its thread cannot be stopped.
The route's live voice key, microphone consent and audio limits still apply to every segment.

Only while a live voice target with a key exists (ai_settings.live_target, the gate of every line in the live voice)
and the patient's robot microphone consent is current (the robot's listener needs it already: the task's
`microphone`). Nothing is stored. The logs carry the audio's length, the language and the time, never the words, the
audio or the key. Release gate: the patient's audio goes to OpenAI, which the microphone switch and the robot notice
say never happens, so this is for test installations only (a live voice target needs LIVE_VOICE_TEST) until a new
robot notice version and a consent scope cover it (CLAUDE.md, "Quick fixes 2").
"""

import asyncio
import io
import logging
import re
import time
import wave
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import requests

from app.services import ai_settings, side_talk

log = logging.getLogger(__name__)

TRANSCRIBE_URL = "https://api.openai.com/v1/audio/transcriptions"
# OpenAI's docs (checked 19 Oct 2026): gpt-4o-mini-transcribe is a current transcription model (snapshot
# 2025-12-15), takes `language` and `prompt`, and answers {"text"} with response_format json.
STT_MODEL = "gpt-4o-mini-transcribe"
# One try, requests' connect/read timeout. A running thread may finish (and be billed) after we stop waiting.
STT_TIMEOUT_SECONDS = 8
LOCAL_STT_SECONDS = 2.0
TOTAL_STT_SECONDS = 6.0   # leave room for upload/response before the robot's own 8 s (AppClient.stt)
# A server copy of bridge voice.py's done words (23 Nov 2026). The robot re-judges the returned text with its own
# negation and meal rules; this shortcut must not apply negation rules on the server.
DONE_WORDS = ("吃完", "吃好", "吃了", "吃过", "吃過", "吞了", "吞下", "服用了", "好了", "完成",
              "finished", "done", "took it", "taken")
RATE = 16000              # the robot's microphone audio: PCM16 mono 16 kHz
MAX_BYTES = 15 * RATE * 2           # 15 s (480 000 bytes); more is a 413
MIN_BYTES = RATE * 2 // 5           # 0.2 s (6 400 bytes); less is a 422
LANGUAGES = {"zh-TW": "zh", "en": "en"}   # the robot's language as ISO-639-1, as the endpoint takes it
# Who speaks and about what, in the language of the speech (the Traditional one nudges Traditional characters). Never
# the claim's own words: a prompt can be echoed back for a quiet segment.
PROMPTS = {"zh-TW": "一位住在台灣的長輩正在跟照護機器人說話，聊的是吃藥的事。",
           "en": "An older adult in Taiwan is talking to a care robot about their medicine."}
POOL_SIZE = 2   # calls at once, in a pool of their own: a slow answer never holds up the frame decoding
_pool = ThreadPoolExecutor(max_workers=POOL_SIZE, thread_name_prefix="stt")


class SttFailed(Exception):
    """The transcription failed (already logged once): the route answers 502 stt_failed."""


class _Answered(Exception):
    def __init__(self, status: int):
        super().__init__(f"the transcription API answered {status}")


def cloud_key() -> str | None:
    """The live voice connection's OpenAI key while a live voice target with a key exists, else None."""
    target = ai_settings.live_target()
    return target.api_key if target is not None and target.api_key else None


def to_wav(pcm: bytes) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(RATE)
        wav.writeframes(pcm)
    return out.getvalue()


def _words(text: str) -> str:
    return re.sub(r"\W+", "", text).casefold()


def _post(wav: bytes, language: str, api_key: str) -> str:
    """Blocking: the endpoint's transcript, stripped. Raises on any failure; the key is never logged."""
    response = requests.post(TRANSCRIBE_URL, timeout=STT_TIMEOUT_SECONDS,
                             headers={"Authorization": f"Bearer {api_key}"},
                             data={"model": STT_MODEL, "language": LANGUAGES[language], "prompt": PROMPTS[language],
                                   "response_format": "json"},
                             files={"file": ("segment.wav", wav, "audio/wav")})
    if response.status_code != 200:
        raise _Answered(response.status_code)
    answer = response.json()
    text = answer.get("text") if isinstance(answer, dict) else None
    if not isinstance(text, str):
        raise ValueError("no text in the answer")
    if _words(text) == _words(PROMPTS[language]):   # nobody spoke: the endpoint gave the prompt back (13 Dec 2026)
        return ""
    return text.strip()


def _reason(error: Exception) -> str:
    """What the log says went wrong: the status the endpoint answered, "no text", else the error's type. Never the
    error's own text, which can hold the answer's body (the words)."""
    if isinstance(error, _Answered) or (isinstance(error, ValueError) and str(error) == "no text in the answer"):
        return str(error)
    return type(error).__name__


async def transcribe(pcm: bytes, language: str, api_key: str) -> dict:
    """{"text", "model", "ms"} for the segment (`language` zh-TW or en), within TOTAL_STT_SECONDS.
    Race the decoders: local done words win immediately; other local words are fallback when the cloud fails or
    the deadline expires. SttFailed when no fallback exists. Cancel waiting, never wait for a running cloud thread.
    """
    seconds = len(pcm) / (RATE * 2)
    started = time.monotonic()
    local_text = ""

    async def local_decode() -> str:
        models = side_talk.Models.loaded()
        if models is not None and models.words:
            try:
                samples = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768.0
                answer = await asyncio.wait_for(side_talk.transcribe_one(models, samples), LOCAL_STT_SECONDS)
                return answer["text"].strip()
            except Exception as error:
                log.warning("local speech-to-text failed (%s)", type(error).__name__)
        return ""

    future = asyncio.get_running_loop().run_in_executor(_pool, _post, to_wav(pcm), language, api_key)
    local = asyncio.create_task(local_decode())
    pending = {future, local}
    cloud_error = None
    try:
        while pending:
            done, pending = await asyncio.wait(pending, timeout=max(0, TOTAL_STT_SECONDS - (time.monotonic() - started)),
                                               return_when=asyncio.FIRST_COMPLETED)
            if not done:
                raise TimeoutError()
            if local in done:
                local_text = local.result()
                if any(word in local_text.casefold() for word in DONE_WORDS):
                    text, model = local_text, "sensevoice"
                    break
            if future in done:
                try:
                    text, model = future.result(), STT_MODEL
                    break
                except Exception as error:
                    cloud_error = error   # allow the bounded local decode to finish before using its fallback
        else:
            raise cloud_error
    except Exception as error:
        log.warning("speech-to-text failed (%s): %.1f s of %s audio, %d ms", _reason(error), seconds, language,
                    round((time.monotonic() - started) * 1000))
        if not local_text:
            raise SttFailed() from None
        text, model = local_text, "sensevoice"
    finally:
        # Cancelling the asyncio future stops waiting, not a request already running in the pool. Retrieve any
        # completed exception too, so a cloud failure after a local done phrase never becomes an unhandled error.
        future.cancel()
        local.cancel()
        await asyncio.gather(future, local, return_exceptions=True)
    ms = round((time.monotonic() - started) * 1000)
    log.info("speech-to-text: %.1f s of %s audio in %d ms (%s)", seconds, language, ms, model)
    return {"text": text, "model": model, "ms": ms}
