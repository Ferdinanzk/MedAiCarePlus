"""The patient's voice, read for their mood at every utterance (8 Nov 2026).

The relay told GPT-Live the patient's mood from their words (affect.detect, a lexicon) or, when the words said
nothing, from the camera's reading of their face. Most sentences carry no feeling word, and an older adult can say
「沒事」 in a sad voice, so the voice itself is read too: a speech-emotion model runs here, on the server, on the
patient's own microphone audio, one reading per utterance. The audio never leaves the laptop for this; only the
label reaches GPT-Live, inside the mood note, as the face's label already does.

- Utterances: cuts the robot's microphone stream (PCM16 mono 16 kHz, any frame size) into utterances with an
  energy voice detector that follows the room's noise floor. Every frame while Reachy makes sound (GPT-Live's voice,
  the robot's own lines) is skipped, and the caller keeps ECHO_TAIL_SECONDS after it as echo too, so Reachy's own
  voice is never read as the patient's. An utterance ends after HANGOVER_SECONDS of quiet, at Reachy's next sound,
  or at MAX_SECONDS; one EARLY_SECONDS long gets an early reading while the patient still speaks, so a long sad
  sentence is told to GPT-Live before it answers.
- VoiceEmotionModel: the ONNX speech-emotion model in models/voice_emotion/ (since 10 Dec 2026 the team's compact
  ECAPA-TDNN, SER v3, the voice model the robot app already runs at the pill watch; its README: the model, its
  licence, its SHA-256 and what it scored on Mandarin speech), loaded once; read() answers {probs, top, confidence,
  seconds, ms} with probs over KINDS. Without the file the voice is not read and nothing else changes.
- kind(reading): the affect a reading shows clearly (sad, worried, happy), at the per-kind thresholds in
  VOICE_MIN, chosen on Mandarin speech so that a quiet everyday voice is rarely called sad.

Each utterance also carries its signal-to-noise ratio (snr_db, 16 Nov 2026: the voiced windows' RMS against the
noise floor at its end), which the relay adds to its reading: the model read plain voices as sad under faint noise
(AB_REPORT of 8 Nov), so affect.fuse weighs the voice by it. Utterances also keeps the floor and the last time a window
was loud enough to be speech (last_voiced_at), for the relay's energy check at a speech onset.
"""

import asyncio
import hashlib
import logging
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from app import config

log = logging.getLogger(__name__)

RATE = 16000
KINDS = ("sad", "worried", "happy", "angry", "neutral", "other")
# The model's labels in its output order (the robot app's multimodal/labels.py BRANCH_LABELS["speech"], the
# training config's emotions), folded onto KINDS: fear is worry, surprise and disgust are other.
LABELS = ("neutral", "happy", "sad", "angry", "surprise", "fear", "disgust")
LABEL_KIND = {"neutral": "neutral", "happy": "happy", "sad": "sad", "angry": "angry", "surprise": "other",
              "fear": "worried", "disgust": "other"}
# The clear-reading thresholds per affect (the summed probability of the kind). Measured on CASIA (Mandarin, 4
# speakers, 6 emotions, the same 50 sentences in each; models/voice_emotion/README.md), with the ONNX Runtime the app
# image runs: at P(sad) >= 0.5 the model caught 64 of 200 sad clips, and 97 % of the clips it called sad were sad
# or afraid (1 of 200 neutral clips and 1 of 200 happy ones were called sad; the wav2vec2 model before it, at 0.35,
# caught 59 with 8 neutral ones). Its fear and its happiness are not trusted on Mandarin (it never called a CASIA
# clip afraid), so the voice only ever says "sad": worry and happiness are left to the words and the face.
VOICE_MIN = {"sad": 0.5}
# pearlyjam21/multimodal-emotion-zh, speech/ser_ecapa_v3.onnx (revision dfe50117), kept as ser_ecapa_v3.onnx
MODEL_SHA256 = "b09035153943a68c8bcd30fb4193f6a6cae628a5a66ca019fadf4db6d3f8037d"
# How the robot app reads a sentence with the same model (multimodal/speech.py): up to MAX_SINGLE_SECONDS in one
# piece (it was trained on 1.5-4 s crops), a longer one as WINDOW_SECONDS windows every HOP_SECONDS, their
# probabilities averaged
WINDOW_SECONDS = 3.0
HOP_SECONDS = 1.5
MAX_SINGLE_SECONDS = 4.0

# The voice detector
WINDOW = 320                 # samples per energy window (20 ms)
MIN_SPEECH_RMS = 200.0       # never speech below this RMS (of 32768), whatever the noise floor
SPEECH_FACTOR = 3.0          # speech: RMS at least this many times the noise floor
# The noise floor follows the quiet windows (FLOOR_FOLLOW of the way each window) and creeps up under speech by
# FLOOR_CREEP a window, so a room that got louder (a TV) becomes the floor in about 15 s, while 10 s of one
# speaker's talk raises it by only a quarter of the way to their voice.
FLOOR_FOLLOW = 0.05
FLOOR_CREEP = 0.0005
HANGOVER_SECONDS = 0.4       # this much quiet ends an utterance
MIN_VOICED_SECONDS = 0.6     # shorter speech (a cough, 「嗯」) gets no reading
EARLY_SECONDS = 2.0          # an utterance this long gets one reading while it goes on
MAX_SECONDS = 10.0           # a longer one is cut here and read; the rest is a new utterance
READ_MAX_SECONDS = 8.0       # the model reads at most the last this many seconds of an utterance


@dataclass
class Utterance:
    pcm: bytes
    seconds: float           # the whole utterance's length
    voiced_seconds: float    # of which the detector heard speech
    ended_at: float          # the caller's clock at its last frame
    early: bool = False      # read while the patient still speaks; the full one follows
    snr_db: float | None = None   # its voiced windows' RMS against the noise floor at its end, in dB


class Utterances:
    """The patient's utterances in the robot's microphone stream (see the module's docstring). floor: the room's
    noise floor (RMS, None before the first window); last_voiced_at: the caller's clock at the last window loud
    enough to be speech (None before any)."""

    def __init__(self):
        self._carry = b""
        self._floor: float | None = None
        self._chunks: list[bytes] = []
        self._voiced = self._quiet = 0   # windows of speech in the open utterance, and of quiet since its last
        self._voiced_power = 0.0         # the sum of those speech windows' mean squares
        self._early_sent = False
        self.last_voiced_at: float | None = None

    @property
    def floor(self) -> float | None:
        return self._floor

    def _snr_db(self) -> float | None:
        """The open utterance's voiced RMS against the floor now, in dB (the floor taken as at least RMS 1)."""
        if not self._voiced:
            return None
        rms = (self._voiced_power / self._voiced) ** 0.5
        return round(20 * float(np.log10(max(rms, 1.0) / max(self._floor or 0.0, 1.0))), 1)

    def _close(self, now: float, keep_quiet: bool = False) -> Utterance | None:
        chunks = self._chunks if keep_quiet else self._chunks[:len(self._chunks) - self._quiet]
        voiced, snr_db = self._voiced * WINDOW / RATE, self._snr_db()
        self._chunks, self._voiced, self._quiet, self._early_sent = [], 0, 0, False
        self._voiced_power = 0.0
        if voiced < MIN_VOICED_SECONDS or not chunks:
            return None
        pcm = b"".join(chunks)
        return Utterance(pcm, len(pcm) / 2 / RATE, voiced, now, snr_db=snr_db)

    def feed(self, pcm: bytes, now: float, echo: bool = False) -> list[Utterance]:
        """One microphone frame; returns the utterances it completed (and an early reading's copy). `echo`: Reachy
        makes sound now, so the frame is not the patient's alone: it is skipped, and it ends an open utterance."""
        if echo:
            self._carry = b""
            done = self._close(now) if self._chunks else None
            return [done] if done is not None else []
        data, out = self._carry + pcm, []
        whole = len(data) // (2 * WINDOW) * (2 * WINDOW)
        self._carry = data[whole:]
        samples = np.frombuffer(data[:whole], dtype="<i2").astype(np.float32).reshape(-1, WINDOW)
        for index, window in enumerate(samples):
            level = float(np.sqrt(np.mean(window * window)))
            speech = level >= max(MIN_SPEECH_RMS, SPEECH_FACTOR * (self._floor or 0.0))
            if self._floor is None:
                self._floor = level
            else:
                self._floor += (FLOOR_CREEP if speech else FLOOR_FOLLOW) * (level - self._floor)
            if speech:
                self.last_voiced_at = now
            raw = data[index * 2 * WINDOW:(index + 1) * 2 * WINDOW]
            if not self._chunks:
                if speech:
                    self._chunks, self._voiced, self._quiet = [raw], 1, 0
                    self._voiced_power = level * level
                continue
            self._chunks.append(raw)
            if speech:
                self._voiced, self._quiet = self._voiced + 1, 0
                self._voiced_power += level * level
            else:
                self._quiet += 1
            if self._quiet * WINDOW / RATE >= HANGOVER_SECONDS:
                done = self._close(now)
                if done is not None:
                    out.append(done)
            elif len(self._chunks) * WINDOW / RATE >= MAX_SECONDS:
                done = self._close(now, keep_quiet=True)
                if done is not None:
                    out.append(done)
            elif not self._early_sent and self._voiced * WINDOW / RATE >= EARLY_SECONDS:
                self._early_sent = True
                pcm_so_far = b"".join(self._chunks)
                out.append(Utterance(pcm_so_far, len(pcm_so_far) / 2 / RATE, self._voiced * WINDOW / RATE, now,
                                     early=True, snr_db=self._snr_db()))
        return out


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _hz_to_mel(f):
    return 2595.0 * np.log10(1.0 + f / 700.0)


def _mel_to_hz(m):
    return 700.0 * (10.0 ** (m / 2595.0) - 1.0)


class LogMel:
    """The model's front end, as the robot app computes it (multimodal/speech.py LogMel, the NumPy port of the SER
    training repo's LogMelExtractor, checked there against torchaudio): power spectrum (n_fft 512, a 400-sample
    periodic Hann window centred in it, hop 160), 80 HTK mel bands 20-8000 Hz, log clamped at 1e-5, and each band
    normalised over the piece (mean and sample standard deviation)."""

    def __init__(self, n_fft=512, win_length=400, hop_length=160, n_mels=80, f_min=20.0, f_max=8000.0):
        self.n_fft, self.hop = n_fft, hop_length
        win = 0.5 - 0.5 * np.cos(2 * np.pi * np.arange(win_length) / win_length)
        left = (n_fft - win_length) // 2
        self.window = np.zeros(n_fft)
        self.window[left:left + win_length] = win
        all_freqs = np.linspace(0, RATE // 2, n_fft // 2 + 1)
        f_pts = _mel_to_hz(np.linspace(_hz_to_mel(f_min), _hz_to_mel(f_max), n_mels + 2))
        f_diff = f_pts[1:] - f_pts[:-1]
        slopes = f_pts[None, :] - all_freqs[:, None]
        self.fbank = np.maximum(0.0, np.minimum(-slopes[:, :-2] / f_diff[:-1], slopes[:, 2:] / f_diff[1:]))

    def __call__(self, wave: np.ndarray) -> np.ndarray:
        """wave: [T] float -> normalised log-mel [80, frames] float32."""
        x = np.pad(np.asarray(wave, dtype=np.float64), self.n_fft // 2, mode="reflect")
        n_frames = 1 + (len(x) - self.n_fft) // self.hop
        idx = np.arange(self.n_fft)[None, :] + self.hop * np.arange(n_frames)[:, None]
        spec = np.abs(np.fft.rfft(x[idx] * self.window, axis=1)) ** 2
        log_mel = np.log(np.maximum(spec @ self.fbank, 1e-5)).T
        mean = log_mel.mean(axis=1, keepdims=True)
        std = log_mel.std(axis=1, ddof=1, keepdims=True) + 1e-5
        return ((log_mel - mean) / std).astype(np.float32)


def _windows(x: np.ndarray) -> list[np.ndarray]:
    """The pieces the model reads of one utterance (see MAX_SINGLE_SECONDS)."""
    if len(x) <= MAX_SINGLE_SECONDS * RATE:
        return [x]
    win, hop = int(WINDOW_SECONDS * RATE), int(HOP_SECONDS * RATE)
    starts = list(range(0, len(x) - win + 1, hop))
    if starts[-1] + win < len(x):
        starts.append(len(x) - win)
    return [x[i:i + win] for i in starts]


class VoiceEmotionModel:
    """The speech-emotion model (models/voice_emotion/), or unavailable (`error` says why)."""

    _instance = None

    def __init__(self, path: Path = config.VOICE_EMOTION_MODEL_PATH, threads: int = 2):
        self.session = None
        self.error: str | None = None
        self.labels: list[str] = [LABEL_KIND[name] for name in LABELS]
        self.mel = LogMel()
        try:
            import onnxruntime as ort

            path = Path(path)
            if not path.is_file():
                raise FileNotFoundError(f"no voice emotion model at {path}")
            if MODEL_SHA256 and _sha256(path) != MODEL_SHA256:
                raise ValueError("the voice emotion model failed its integrity check")
            options = ort.SessionOptions()
            options.intra_op_num_threads = threads
            options.inter_op_num_threads = 1
            self.session = ort.InferenceSession(str(path), options, providers=["CPUExecutionProvider"])
        except Exception as exc:
            self.session, self.error = None, str(exc)

    @classmethod
    def get(cls) -> "VoiceEmotionModel":
        if cls._instance is None:
            cls._instance = cls()
            if cls._instance.session is None:
                log.warning("voice emotion off: %s (the mood note reads the words and the face only)",
                            cls._instance.error)
            else:
                log.info("voice emotion model loaded (%d labels)", len(cls._instance.labels))
        return cls._instance

    @property
    def available(self) -> bool:
        return self.session is not None

    def read(self, pcm: bytes) -> dict | None:
        """Blocking: the reading of one utterance (PCM16 mono 16 kHz), or None without a model or audio."""
        if self.session is None or len(pcm) < 2 * int(MIN_VOICED_SECONDS * RATE):
            return None
        started = time.monotonic()
        x = np.frombuffer(pcm[-2 * int(READ_MAX_SECONDS * RATE):], dtype="<i2").astype(np.float32) / 32768.0
        pieces = []
        for window in _windows(x):
            # the model's outputs: the emotion logits (LABELS order) and valence-arousal-dominance, not used here
            logits = self.session.run(None, {"log_mel": self.mel(window)[None]})[0][0].astype(np.float64)
            e = np.exp(logits - logits.max())
            pieces.append(e / e.sum())
        p = np.mean(pieces, axis=0)
        probs = {kind: 0.0 for kind in KINDS}
        for label, value in zip(self.labels, p):
            probs[label] += float(value)
        top = max(probs, key=probs.get)
        return {"probs": {kind: round(value, 3) for kind, value in probs.items()}, "top": top,
                "confidence": round(probs[top], 3), "seconds": round(len(x) / RATE, 2),
                "ms": round((time.monotonic() - started) * 1000)}


def model_off() -> bool:
    """The model was looked for and is not there (it is never loaded here: before the first reading it is not known
    yet, and that is False)."""
    return VoiceEmotionModel._instance is not None and not VoiceEmotionModel._instance.available


_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="voice_emotion")


async def read(pcm: bytes) -> dict | None:
    """The reading of one utterance off the event loop (one at a time, in a thread of its own), or None without a
    model or when it failed (one WARNING; the chat goes on without it)."""
    model = VoiceEmotionModel.get()
    if not model.available:
        return None
    try:
        return await asyncio.get_running_loop().run_in_executor(_pool, model.read, pcm)
    except Exception as exc:
        log.warning("voice emotion reading failed (%s)", type(exc).__name__)
        return None


def kind(reading: dict | None) -> str | None:
    """The affect a voice reading shows clearly: "sad", "worried", "happy", or None."""
    if not isinstance(reading, dict) or not isinstance(reading.get("probs"), dict):
        return None
    probs = reading["probs"]
    clear = [k for k, floor in VOICE_MIN.items() if float(probs.get(k, 0.0)) >= floor]
    return max(clear, key=lambda k: probs[k]) if clear else None


def combine(readings: list[dict]) -> dict | None:
    """One reading for a turn of several utterances: their probabilities weighted by length (early readings of an
    utterance that has a full one are left out by the caller), and their snr_db the same way (None when none has
    one)."""
    readings = [r for r in readings if isinstance(r, dict) and isinstance(r.get("probs"), dict)]
    if not readings:
        return None
    total = sum(max(float(r.get("seconds") or 0.0), 0.1) for r in readings)
    probs = {k: round(sum(max(float(r.get("seconds") or 0.0), 0.1) * float(r["probs"].get(k, 0.0))
                          for r in readings) / total, 3) for k in KINDS}
    top = max(probs, key=probs.get)
    measured = [(max(float(r.get("seconds") or 0.0), 0.1), float(r["snr_db"])) for r in readings
                if isinstance(r.get("snr_db"), (int, float)) and not isinstance(r.get("snr_db"), bool)]
    snr_db = (round(sum(s * db for s, db in measured) / sum(s for s, _ in measured), 1) if measured else None)
    return {"probs": probs, "top": top, "confidence": probs[top], "seconds": round(total, 2),
            "utterances": len(readings), "snr_db": snr_db}
