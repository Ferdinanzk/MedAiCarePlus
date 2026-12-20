"""What is said near 小慈, heard on the home server only (plan of 15 Nov 2026).

The attention gate (services/attention.py) lets GPT-Live hear only speech meant for 小慈. Everything the robot's
microphone sends in a companion live chat also goes here, in memory, never stored, never sent anywhere:

- the name spotter: sherpa-onnx's open-vocabulary keyword spotter (models/attention/kws/) listens for 小慈, 日希 and
  "Reachy" (KEYWORDS) in every frame; a hit is a `name` event within about a second of the word;
- utterances: silero VAD (models/attention/vad/) cuts the stream into utterances, and SenseVoice-Small
  (models/attention/sensevoice/) turns each into text with its language, emotion tag and audio event tag (laughter);
  a `segment` event. The relay uses a segment only for: confirming a name (attention.has_name: the spotter also fires
  on true sound-alikes), the keyword risk screen of side talk (conversation.screen), and 小慈's little reactions to
  side talk (services/overhear.py). Its words are never logged, never stored (except a side-talk turn that screens as
  a risk, which the safety path stores and flags) and never go to any model in the cloud. The one exception to the
  log, only while config.LIVE_VOICE_TEST is on: when a name the spotter heard is rejected, the two characters
  SenseVoice wrote where the name would be (attention.call_candidate, e.g. 小次), never the rest of the words.

Reachy's own sound (the relay's `echo`) is fed as silence, so its voice is never heard as anyone's words or name.
Each chat's SideTalk runs one thread of its own for the spotter and the voice detector; the transcriptions share one
worker thread. Without sherpa-onnx or the model files, SideTalk.create answers None and the gate works with the camera
alone. models/attention/SOURCE.md: the models, their licences and their SHA-256.
"""

import asyncio
import collections
import hashlib
import logging
import queue
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

from app import config

log = logging.getLogger(__name__)

RATE = 16000
# The keyword spotter's tokens: pinyin initials and tonal finals for Chinese, ARPAbet phones for English (its
# tokens.txt); the text after @ is what a hit reports. "Reachy Mini" is caught by its Reachy start (measured 16 Nov
# 2026: 6 of 6 clips, 0.84-1.8 s in). Never add it as a keyword of its own: beside Reachy the shorter one always fires
# first and resets the stream, and a label with a space ('@Reachy Mini') fails to load, which turns all names off.
# The robot's own spotter (the wake call, services/wake.py) uses the same keywords and threshold. 小慈 has a line for
# each tone of cí, all labelled 小慈 (17 Nov 2026, measured on the user's own voice: her cí came out as cì, chī, chí or
# chē, and the one cí line caught 5 of her 10 real calls, the four lines 9, with no hit in 1.85 h of ordinary speech;
# never 'x iǎo ch í', which nearly doubled the false hits on 小吃 / 小池 sentences and caught none of her calls more).
# 21 Nov 2026: the user also wants explicit 小吃 (chī) and 小四 (sì) wake calls.
# Keep one 小慈 label so SenseVoice applies the same bounded call-position confirmation.
KEYWORDS = "x iǎo c í @小慈\nx iǎo c ì @小慈\nx iǎo c ǐ @小慈\nx iǎo c ī @小慈\nx iǎo ch ī @小慈\nx iǎo s ì @小慈\nr ì x ī @日希\nR IY1 CH IY0 @Reachy\n"
KWS_THRESHOLD = 0.15     # 16 of 16 synthetic name clips at 0.15 (15 of 16 at 0.25), 15 Nov 2026; kept on 17 Nov 2026
KWS_SCORE = 1.0
VAD_WINDOW = 512         # silero's window at 16 kHz
VAD_MIN_SILENCE = 0.5    # a pause this long ends an utterance (as the robot's own listener)
VAD_MIN_SPEECH = 0.25
VAD_MAX_SPEECH = 10.0    # a longer utterance is cut here
QUEUE_FRAMES = 250       # 10 s of the robot's 40 ms frames; more waiting frames are dropped (counted)
FRESH_SECONDS = 1.0      # hearing(now): an utterance or queued frames count only while frames keep coming
SENSEVOICE_THREADS = 2

MODEL_SHA256 = {
    "kws/encoder.int8.onnx": "408bbd740838c42d5bf6d1c5b80b3c88b616c7860b92d980328b5b068c76ae48",
    "kws/decoder.onnx": "63a22dd60f40fff082ac3e09afa507f6787da36df76ded2fbe145fa233e22c21",
    "kws/joiner.int8.onnx": "190d4067b4cc20b72a42a1916e69d92052000fb7051a427ebb1bc72a69207dc1",
    "kws/tokens.txt": "2d3f32311f9b692b964da3c90e830258d3e78e013cb0c992dbfb15cd5a1a71b0",
    "sensevoice/model.int8.onnx": "c71f0ce00bec95b07744e116345e33d8cbbe08cef896382cf907bf4b51a2cd51",
    "sensevoice/tokens.txt": "f449eb28dc567533d7fa59be34e2abca8784f771850c78a47fb731a31429a1dc",
    "vad/silero_vad.onnx": "9e2449e1087496d8d4caba907f23e0bd3f78d91fa552479bb9c23ac09cbb1fd6",
}


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _tag(value) -> str:
    """SenseVoice's tags as words: "<|HAPPY|>" -> "HAPPY", "<|zh|>" -> "zh"."""
    return str(value or "").replace("<|", "").replace("|>", "").strip()


class Models:
    """The three models, loaded once (Models.get). `names`: the keyword spotter is there; `words`: SenseVoice is
    there; the voice detector is needed for words. `error` says what is missing."""

    _instance = None
    _lock = threading.Lock()

    def __init__(self, folder: Path | None = None):
        self.folder = Path(folder or config.ATTENTION_MODEL_DIR)
        self.kws = self.recognizer = self.vad_config = None
        self.errors: list[str] = []
        self.kws_lock = threading.Lock()   # one decode at a time on the shared spotter (two chats at once are rare)
        try:
            import sherpa_onnx
        except Exception as exc:
            self.errors.append(f"sherpa-onnx is not installed ({type(exc).__name__})")
            return
        self._sherpa = sherpa_onnx
        keywords = Path(tempfile.gettempdir()) / "medcare_attention_keywords.txt"   # the spotter reads a file
        try:
            self._check("kws/encoder.int8.onnx", "kws/decoder.onnx", "kws/joiner.int8.onnx", "kws/tokens.txt")
            keywords.write_text(KEYWORDS, encoding="utf-8")
            self.kws = sherpa_onnx.KeywordSpotter(
                tokens=str(self.folder / "kws/tokens.txt"), encoder=str(self.folder / "kws/encoder.int8.onnx"),
                decoder=str(self.folder / "kws/decoder.onnx"), joiner=str(self.folder / "kws/joiner.int8.onnx"),
                num_threads=1, keywords_file=str(keywords), keywords_score=KWS_SCORE,
                keywords_threshold=KWS_THRESHOLD, max_active_paths=4, num_trailing_blanks=1, provider="cpu")
        except Exception as exc:
            self.errors.append(f"names off: {exc}")
        try:
            self._check("vad/silero_vad.onnx", "sensevoice/model.int8.onnx", "sensevoice/tokens.txt")
            vad = sherpa_onnx.VadModelConfig()
            vad.silero_vad.model = str(self.folder / "vad/silero_vad.onnx")
            vad.silero_vad.min_silence_duration = VAD_MIN_SILENCE
            vad.silero_vad.min_speech_duration = VAD_MIN_SPEECH
            vad.silero_vad.max_speech_duration = VAD_MAX_SPEECH
            vad.sample_rate = RATE
            self.vad_config = vad
            self.recognizer = sherpa_onnx.OfflineRecognizer.from_sense_voice(
                model=str(self.folder / "sensevoice/model.int8.onnx"),
                tokens=str(self.folder / "sensevoice/tokens.txt"), num_threads=SENSEVOICE_THREADS, use_itn=True,
                language="auto")
        except Exception as exc:
            self.vad_config = self.recognizer = None
            self.errors.append(f"side-talk words off: {exc}")

    def _check(self, *names: str) -> None:
        for name in names:
            path = self.folder / name
            if not path.is_file():
                raise FileNotFoundError(f"no {name} under {self.folder}")
            if _sha256(path) != MODEL_SHA256[name]:
                raise ValueError(f"{name} failed its integrity check")

    @classmethod
    def get(cls) -> "Models":
        with cls._lock:
            if cls._instance is None:
                cls._instance = cls()
                if cls._instance.errors:
                    log.warning("attention models: %s", "; ".join(cls._instance.errors))
                else:
                    log.info("attention models loaded: name spotter, voice detector, SenseVoice")
            return cls._instance

    @classmethod
    def loaded(cls) -> "Models | None":
        """The models once get() has loaded them, else None: never loads them (the heartbeat's wake_call must not wait
        for SenseVoice, services/wake.py)."""
        return cls._instance

    @property
    def names(self) -> bool:
        return self.kws is not None

    @property
    def words(self) -> bool:
        return self.recognizer is not None and self.vad_config is not None

    def new_vad(self):
        return self._sherpa.VoiceActivityDetector(self.vad_config, buffer_size_in_seconds=30)

    def transcribe(self, samples: np.ndarray) -> dict:
        """Blocking: SenseVoice on one utterance (float32 at 16 kHz): {text, lang, emotion, event, ms}."""
        started = time.monotonic()
        stream = self.recognizer.create_stream()
        stream.accept_waveform(RATE, samples)
        self.recognizer.decode_stream(stream)
        result = stream.result
        return {"text": str(result.text or "").strip(), "lang": _tag(getattr(result, "lang", "")),
                "emotion": _tag(getattr(result, "emotion", "")), "event": _tag(getattr(result, "event", "")),
                "ms": round((time.monotonic() - started) * 1000)}

    def utterances(self, samples: np.ndarray) -> list[dict]:
        """Blocking: the utterances in a stretch of audio (float32 at 16 kHz, read whole, so one still being said at its
        end counts too): {start, end, text} in seconds of it, the ones with no words left out."""
        vad, found = self.new_vad(), []

        def ended() -> None:
            while not vad.empty():   # taken as they come: the detector keeps only the last 30 s
                segment = vad.front
                start, audio = int(segment.start), np.array(segment.samples, dtype=np.float32)
                vad.pop()
                text = self.transcribe(audio)["text"]
                if text:
                    found.append({"start": start / RATE, "end": (start + len(audio)) / RATE, "text": text})

        for index in range(0, len(samples) - VAD_WINDOW + 1, VAD_WINDOW):
            vad.accept_waveform(samples[index:index + VAD_WINDOW])
            ended()
        vad.flush()
        ended()
        return found


_decode_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="side_talk")


async def transcribe_one(models: Models, samples: np.ndarray) -> dict:
    """SenseVoice on one utterance (float32 at 16 kHz) off the event loop, on the transcriptions' one worker thread,
    which the chats' listeners share: the wake call's confirmation (services/wake.py). Models.transcribe's answer."""
    return await asyncio.wrap_future(_decode_pool.submit(models.transcribe, samples))


async def utterances(pcm: bytes) -> list[dict] | None:
    """The utterances in PCM16 mono 16 kHz audio (Models.utterances), on the transcriptions' worker thread: the last
    words of a chat the web page ended (services/live_web_end.py). None while the models are not loaded here."""
    models = Models.loaded()
    if models is None or not models.words:
        return None
    samples = np.frombuffer(pcm[:len(pcm) - len(pcm) % 2], dtype="<i2").astype(np.float32) / 32768.0
    return await asyncio.wrap_future(_decode_pool.submit(models.utterances, samples))


_CUT = object()   # the listener's queue: the chat ends now, so the utterance being heard ends here (SideTalk.finish)


class SideTalk:
    """One live chat's listener (module docstring). The relay calls feed() for every microphone frame (never
    blocking: a full queue drops the frame, counted in `dropped`), poll() for the events, and close() at the end.

    Events, on the relay's clock: {"kind": "name", "word", "at", "start"} (start: when the utterance the name came in
    began, as the voice detector heard it, else None) and {"kind": "segment", "start", "end", "side", "text", "lang",
    "emotion", "event", "ms"} (side: most of its frames were fed as side talk)."""

    def __init__(self, models: Models):
        self.models = models
        self.dropped = 0
        self._frames: queue.Queue = queue.Queue(maxsize=QUEUE_FRAMES)
        self._events: collections.deque = collections.deque()
        self._closed = False
        self._fed = 0                            # samples fed to the voice detector
        self._last_time = 0.0                    # the relay's clock at the latest frame
        self._fed_at: float | None = None        # the relay's clock at the latest feed() (the listener may lag it)
        self._sides: collections.deque = collections.deque()   # (sample index at a frame's end, side)
        self._speech_start: float | None = None  # when the voice detector's current utterance began
        self._speaking = False                   # the voice detector is in an utterance
        self._finishing = self._cut = False      # finish() waits for its last words; it ended the last utterance
        self._pending: set = set()               # its utterances being transcribed
        self._thread = threading.Thread(target=self._run, name="side_talk", daemon=True)
        self._thread.start()

    @classmethod
    def create(cls, models: Models | None = None) -> "SideTalk | None":
        models = models or Models.get()
        if not (models.names or models.words):
            return None
        return cls(models)

    def feed(self, pcm: bytes, now: float, *, echo: bool, side: bool) -> None:
        if self._closed:
            return
        self._fed_at = now
        try:
            self._frames.put_nowait((pcm, now, echo, side))
        except queue.Full:
            self.dropped += 1

    def hearing(self, now: float | None = None) -> bool:
        """Whether a segment may still come of what it heard: its voice detector is in an utterance or frames wait for
        it, an utterance is being transcribed, or a segment waits for the next poll (the relay's
        LiveRelay.patient_speaking: a reminder waits for it). Given the relay's clock `now`, the utterance and the waiting frames count only while frames came within
        FRESH_SECONDS: a microphone that stops mid-utterance never ends it, and would hold the reminder for ever."""
        fresh = now is None or (self._fed_at is not None and now - self._fed_at <= FRESH_SECONDS)
        return (bool(self._pending) or bool(self._events)
                or (fresh and (self._speaking or not self._frames.empty())))

    def poll(self) -> list[dict]:
        events = []
        while self._events:
            events.append(self._events.popleft())
        return events

    async def finish(self) -> list[dict]:
        """The chat ends (services/live_web_end.py) and no more audio comes: the utterance being heard ends here, also
        mid-sentence, and the events still to come are returned once they are all in. That may be long after the chat:
        the transcriptions share one worker. A close() meanwhile waits for it; then the listener is closed."""
        self._finishing = True
        try:
            while self._thread.is_alive():
                try:
                    self._frames.put_nowait(_CUT)
                    break
                except queue.Full:   # it is QUEUE_FRAMES behind
                    await asyncio.sleep(0.02)
            while self._pending or (not self._cut and self._thread.is_alive()):
                await asyncio.sleep(0.02)
            return self.poll()
        finally:
            self._finishing = False
            self.close()

    def close(self) -> None:
        if self._finishing:
            return
        self._closed = True
        try:
            self._frames.put_nowait(None)
        except queue.Full:
            pass

    # ── the listener's own thread ─────────────────────────────────────────────────────────────────────────────

    def _time_of(self, sample: int) -> float:
        """The relay's clock at a sample of the stream (the robot sends in real time)."""
        return self._last_time - (self._fed - sample) / RATE

    def _side_share(self, start: int, end: int) -> float:
        frames = [side for at, side in self._sides if start < at <= end + VAD_WINDOW]
        return sum(frames) / len(frames) if frames else 0.0

    def _run(self) -> None:
        models = self.models
        try:
            stream = models.kws.create_stream() if models.names else None
            vad = models.new_vad() if models.words else None
            carry = np.zeros(0, dtype=np.float32)

            def ended() -> None:
                while not vad.empty():
                    segment = vad.front
                    start, audio = int(segment.start), np.array(segment.samples, dtype=np.float32)
                    vad.pop()
                    self._transcribe(audio, self._time_of(start), self._time_of(start + len(audio)),
                                     self._side_share(start, start + len(audio)) >= 0.5)

            while not self._closed:
                item = self._frames.get()
                if item is None:
                    break
                if item is _CUT:
                    if vad is not None:
                        vad.flush()
                        ended()
                    self._speaking, self._cut = False, True
                    continue
                pcm, now, echo, side = item
                samples = np.frombuffer(pcm[:len(pcm) - len(pcm) % 2], dtype="<i2").astype(np.float32) / 32768.0
                if echo:
                    samples = np.zeros_like(samples)   # Reachy's own voice: nobody's words, never a name
                self._last_time = now
                if stream is not None:
                    with models.kws_lock:
                        stream.accept_waveform(RATE, samples)
                        while models.kws.is_ready(stream):
                            models.kws.decode_stream(stream)
                            word = models.kws.get_result(stream)
                            if word:
                                models.kws.reset_stream(stream)
                                self._events.append({"kind": "name", "word": word, "at": now,
                                                     "start": self._speech_start if self._speaking else None})
                if vad is None:
                    continue
                data = np.concatenate([carry, samples])
                whole = len(data) // VAD_WINDOW * VAD_WINDOW
                for index in range(0, whole, VAD_WINDOW):
                    vad.accept_waveform(data[index:index + VAD_WINDOW])
                carry = data[whole:]
                self._fed += whole
                self._last_time = now - len(carry) / RATE
                self._sides.append((self._fed, side))
                while self._sides and self._fed - self._sides[0][0] > (VAD_MAX_SPEECH + 5) * RATE:
                    self._sides.popleft()
                detected = bool(vad.is_speech_detected())
                if detected and not self._speaking:
                    self._speech_start = self._last_time - VAD_MIN_SPEECH
                ended()
                self._speaking = detected   # after an ended utterance went to be transcribed: hearing() never gaps
        except Exception:
            log.exception("side talk: the listener stopped (names and side talk are off for this chat)")
            self._events.append({"kind": "error"})

    def _transcribe(self, audio: np.ndarray, start: float, end: float, side: bool) -> None:
        def done(future) -> None:
            try:
                result = future.result()
            except Exception as exc:
                log.warning("side talk: an utterance could not be transcribed (%s)", type(exc).__name__)
            else:
                if not self._closed:
                    self._events.append({"kind": "segment", "start": start, "end": end, "side": side, **result})
            finally:
                self._pending.discard(future)   # after its segment is in the events: hearing() never gaps

        future = _decode_pool.submit(self.models.transcribe, audio)
        self._pending.add(future)
        future.add_done_callback(done)
