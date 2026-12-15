"""Facial expression during each camera dose session: one result per (session, dose), whatever the dose's outcome.

MonitorSession scores the verified patient's face all through a dose session (services/monitor_service.py), also
while a hand covers the mouth (the pill going in), but marks those samples `occluded`. The seed-43 model was trained
on uncovered faces, and a covered mouth shifts it systematically, not randomly: measured on public faces with
synthetic occluders, 'happy' falls and 'surprise' and 'angry' rise (angry >= 0.6 in 3-7 % of covered crops, 0.5 %
uncovered). So a dose's result prefers the uncovered samples from just before the hand's approach and just after it
comes away (PRE_SECONDS / POST_SECONDS around the intake event), and reports how much of that window was covered.

A result is written once per dose session (table dose_emotion), when the session resolves the dose: a camera commit,
a request to family (the robot's confirmation), the patient's claim. The write waits POST_SECONDS after the event so
the result has its after-samples, or happens when the session ends first (also for a dose the session left pending).
It never blocks or fails the dose recording: it runs after it, in the background, and logs its own errors. It is
written only while the patient's consent stands (core, plus robot_camera for a robot's session).

Analysis results only (core notice section 4, "Mood: facial-expression analysis results at medication time"); no
image is kept, and a result never covers more than the session's last KEEP_SECONDS of scoring. Not an alert source:
emotion_alert_job reads only the `emotion` table (the one 'during_ingestion' row a camera commit writes, as before),
never these rows.

Face, voice and words (16 Nov 2026). The face alone said little about a patient's claim 「我吃完了」, so a robot dose
also reads what the patient said around it: each segment of the robot's 「我吃完了」 listener that reaches
/api/device/stt while the session runs is scored by the server's voice model (services/voice_emotion.py) and its
transcript by the words lexicon (affect.detect), and the robot's own summary (robot app 0.18.4) may add its voice and
words branches. `snapshot` is the face reading of the live session when the robot files a request or an event (the
row comes later); `fuse_modalities` joins face, voice and words into one mood; the row's `modalities` keeps each
branch and the fused mood. The family's LINE mood line uses the face alone (dose_report.family_face): the voice and
the words are shown in the app only. Labels and numbers only: never the words or the audio.
"""

import asyncio
import datetime
import json
import logging
import time

from app.database import get_pool
from app.services import consent_service, dose_report, schedule, voice_emotion
from app.services.emotion_service import LABELS

log = logging.getLogger(__name__)

PRE_SECONDS = 5.0             # before the hand's approach: the face as the patient picks up the pill
POST_SECONDS = 5.0            # after the hand comes away: the face right after swallowing
TIMELINE_PAD_SECONDS = 10.0   # the stored timeline covers the event plus this much on each side
TIMELINE_MAX_POINTS = 60
MIN_UNOCCLUDED = 2            # uncovered samples around the event needed for an 'event' result
MOSTLY_OCCLUDED = 0.5         # covered share from which the result is shown as less reliable
MIN_RELIABLE_SAMPLES = 4      # fewer faces behind a result, or a weaker top class (of 7), is shown as uncertain
MIN_RELIABLE_SCORE = 0.4
KEEP_SECONDS = 120.0          # samples a session keeps, and the most a result covers (totals only count samples)
SAMPLE_CAP = 1000
FINALIZE_SLACK = 0.5          # the delayed write runs this long after the after-window closes
# A confirmation request notes its resolution inside the request's transaction (dose_confirmation.create): the
# delayed write reads the dose's outcome at least this long after, once that transaction has committed.
RESOLVE_FLOOR_SECONDS = 2.0

# Voice and words around the dose (16 Nov 2026): one reading per listener segment, the last KEEP_SECONDS of them.
BRANCH_CAP = 60
# The voice is trusted for sadness only (voice_emotion.VOICE_MIN: its fear and happiness are not trusted on
# Mandarin), at the server model's measured threshold, and by its signal-to-noise ratio: none at VOICE_SNR_LOW dB or
# below (the 8 Nov A/B: faint microphone noise read as sad at 0.8-0.98), fully from VOICE_SNR_HIGH. A reading without
# a ratio (the robot's own voice model, an older server model) counts VOICE_UNKNOWN_WEIGHT.
VOICE_SAD_MIN = voice_emotion.VOICE_MIN["sad"]
VOICE_SNR_LOW, VOICE_SNR_HIGH = 10.0, 20.0
VOICE_UNKNOWN_WEIGHT = 0.5
# The voice model's kinds (voice_emotion.KINDS) as the 7 labels; 'other' (disgust, surprise) is split between them.
VOICE_LABELS = {"sad": "sad", "worried": "fear", "happy": "happy", "angry": "angry", "neutral": "neutral"}
# A segment's words (affect.detect: sad, worried, happy or nothing) as probabilities: its feeling, or neutral when it
# names none, gets WORDS_P and the other labels share the rest.
WORDS_LABELS = {"sad": "sad", "worried": "fear", "happy": "happy"}
WORDS_P = 0.8
SOURCES = ("face", "voice", "words")

OUTCOMES =("recorded", "taken_other", "sent_to_family", "patient_claim", "skipped", "unresolved")
BASES = ("event", "event_during", "session", "occluded_only", "none")

_tasks: set = set()
_pending_results: dict[tuple[int, int], object] = {}


# ── samples (called by monitor_service under the session lock) ──

def new_totals() -> dict:
    """Whole-session sample counts; the sample list (and so every average) keeps only KEEP_SECONDS."""
    return {"n": 0, "occluded": 0, "server": 0, "robot": 0}


def _vector(probabilities: dict) -> list[float]:
    return [float(probabilities.get(name, 0.0)) for name in LABELS]


def add_sample(state, t: float, probabilities: dict, occluded: bool, source: str) -> None:
    """One scored face of the session's patient: t is the monotonic arrival time of its frame's landmark packet."""
    samples = state.emotion_samples
    samples.append((t, probabilities, bool(occluded), source))
    cutoff = t - KEEP_SECONDS
    if samples[0][0] < cutoff or len(samples) > SAMPLE_CAP:
        samples[:] = [sample for sample in samples if sample[0] >= cutoff][-SAMPLE_CAP:]
    totals = state.emotion_totals
    totals["n"] += 1
    totals[source if source in ("server", "robot") else "server"] += 1
    if occluded:
        totals["occluded"] += 1


def unoccluded_mean(samples, since: float) -> dict | None:
    """Mean probabilities of the uncovered samples from `since` on (a commit's candidate), or None."""
    vectors = [_vector(sample[1]) for sample in samples
               if sample[0] >= since and not (len(sample) > 2 and sample[2])]
    mean = _mean(vectors)
    return {name: float(value) for name, value in zip(LABELS, mean)} if mean else None


def _number(value) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _keep(samples: list, sample: tuple) -> None:
    samples.append(sample)
    cutoff = sample[0] - KEEP_SECONDS
    samples[:] = [s for s in samples if s[0] >= cutoff][-BRANCH_CAP:]


def voice_labels(probs) -> dict | None:
    """A voice reading's probabilities (voice_emotion.KINDS, or already the 7 labels) as the 7 labels, or None."""
    if not isinstance(probs, dict):
        return None
    out = dict.fromkeys(LABELS, 0.0)
    for kind, value in probs.items():
        p = _number(value)
        if p is None or p < 0:
            continue
        if kind == "other":
            out["disgust"] += p / 2
            out["surprise"] += p / 2
        elif kind in VOICE_LABELS or kind in out:
            out[VOICE_LABELS.get(kind, kind)] += p
    total = sum(out.values())
    return {name: round(value / total, 4) for name, value in out.items()} if total > 0 else None


def add_voice(state, t: float, reading: dict | None) -> bool:
    """The voice model's reading (voice_emotion.read) of one listener segment heard during the session's dose: its
    probabilities as the 7 labels, its length and signal-to-noise ratio (snr_db, when the reading has one). True when
    it was kept. Labels and numbers only, never the audio."""
    probabilities = voice_labels((reading or {}).get("probs")) if isinstance(reading, dict) else None
    if probabilities is None:
        return False
    _keep(state.voice_samples, (t, probabilities, _number(reading.get("seconds")), _number(reading.get("snr_db"))))
    return True


def add_words(state, t: float, kind: str | None) -> None:
    """What one listener segment's transcript says (affect.detect's kind; None: no feeling word), never the words."""
    _keep(state.words_samples, (t, WORDS_LABELS.get(kind or "", "neutral")))


# ── the per-dose result (pure) ──

def _mean(vectors: list[list[float]]) -> list[float] | None:
    if not vectors:
        return None
    return [sum(column) / len(vectors) for column in zip(*vectors)]


def _named(vector: list[float] | None) -> dict | None:
    return {name: round(value, 4) for name, value in zip(LABELS, vector)} if vector else None


def _dominant(vector: list[float] | None) -> tuple[str | None, float | None]:
    """Soft vote: the class with the highest mean probability, as the camera commit does."""
    if not vector:
        return None, None
    index = max(range(len(LABELS)), key=lambda i: vector[i])
    return LABELS[index], round(vector[index], 4)


def _occluded(sample) -> bool:
    return bool(sample[2]) if len(sample) > 2 else False


def _share(samples) -> float | None:
    return round(sum(1 for s in samples if _occluded(s)) / len(samples), 3) if samples else None


def _phase(samples) -> dict:
    """One phase (before / during / after the intake event). Its probabilities are the uncovered samples' mean, or,
    when every sample was covered, all of them with occluded=True (biased: shown as less reliable)."""
    clear = [_vector(s[1]) for s in samples if not _occluded(s)]
    occluded = not clear and bool(samples)
    mean = _mean(clear) if clear else _mean([_vector(s[1]) for s in samples])
    dominant, score = _dominant(mean)
    return {"n": len(samples), "n_unoccluded": len(clear), "occluded_share": _share(samples),
            "probabilities": _named(mean), "dominant": dominant, "score": score, "occluded": occluded}


def _timeline(samples, low: float, high: float, origin: float) -> list[list]:
    """[seconds from origin, class index, its score, mouth covered] per sample, at most TIMELINE_MAX_POINTS."""
    points = []
    for sample in samples:
        if low <= sample[0] <= high:
            vector = _vector(sample[1])
            index = max(range(len(LABELS)), key=lambda i: vector[i])
            points.append([round(sample[0] - origin, 2), index, round(vector[index], 3), _occluded(sample)])
    if len(points) > TIMELINE_MAX_POINTS:
        last = len(points) - 1
        points = [points[round(i * last / (TIMELINE_MAX_POINTS - 1))] for i in range(TIMELINE_MAX_POINTS)]
    return points


def _scored_by(totals: dict) -> str:
    server, robot = totals.get("server", 0), totals.get("robot", 0)
    if server and robot:
        return "mixed"
    return "server" if server else "robot" if robot else "none"


def summarize(samples, totals: dict, event: tuple[float, float] | None, now: float) -> dict:
    """The dose's result from a session's samples, its totals and its latest intake event (start, end), monotonic.
    `now` is the moment the result describes (finalize: the session's last activity, so a session ended long after
    its last frame is still described by its frames).

    Basis, in order of preference:
      event         uncovered samples in the PRE_SECONDS before the approach and the POST_SECONDS after the hand
                    came away (at least MIN_UNOCCLUDED);
      event_during  otherwise any uncovered sample in that window, the intake itself included;
      session       otherwise (or with no event: a claim, a dose left pending) the uncovered samples of the
                    KEEP_SECONDS before `now`, never a longer stretch of the session;
      occluded_only no uncovered sample there: the covered ones (systematically biased, shown as less reliable);
      none          nothing was scored.
    """
    samples = sorted(samples, key=lambda s: s[0])
    recent = [s for s in samples if now - KEEP_SECONDS <= s[0] <= now]
    n_total = int(totals.get("n", 0))
    unoccluded_total = n_total - int(totals.get("occluded", 0))
    basis, mean, basis_samples, phases = None, None, 0, None
    if event is not None:
        start, end = event
        before = [s for s in samples if start - PRE_SECONDS <= s[0] < start]
        during = [s for s in samples if start <= s[0] <= end]
        after = [s for s in samples if end < s[0] <= end + POST_SECONDS]
        window = before + during + after
        phases = {"before": _phase(before), "during": _phase(during), "after": _phase(after),
                  "event_seconds": round(end - start, 2)}
        share = _share(window)
        around = [_vector(s[1]) for s in before + after if not _occluded(s)]
        clear_window = [_vector(s[1]) for s in window if not _occluded(s)]
        if len(around) >= MIN_UNOCCLUDED:
            basis, mean, basis_samples = "event", _mean(around), len(around)
        elif clear_window:
            basis, mean, basis_samples = "event_during", _mean(clear_window), len(clear_window)
        timeline = {"origin": "event_start",
                    "points": _timeline(samples, start - TIMELINE_PAD_SECONDS, end + TIMELINE_PAD_SECONDS, start)}
    else:
        window = recent
        share = _share(recent)
        timeline = {"origin": "resolved", "points": _timeline(samples, now - KEEP_SECONDS, now, now)}
    if basis is None:
        clear_recent = [_vector(s[1]) for s in recent if not _occluded(s)]
        covered = window or recent
        if clear_recent:
            basis, mean, basis_samples = "session", _mean(clear_recent), len(clear_recent)
        elif covered:
            basis, mean, basis_samples = "occluded_only", _mean([_vector(s[1]) for s in covered]), len(covered)
        else:
            basis = "none"
    dominant, score = _dominant(mean)
    return {"samples": n_total, "unoccluded_samples": unoccluded_total, "occluded_share": share,
            "basis": basis, "basis_samples": basis_samples, "probabilities": _named(mean),
            "dominant": dominant, "dominant_score": score, "phases": phases, "timeline": timeline,
            "scored_by": _scored_by(totals)}


def outcome_for(intake_status: str | None, confirmation_source: str | None, recorded_here: bool) -> str:
    """How the session's dose was resolved: a confirmation request made during the session decides it (a patient
    claim or a request to family, whatever family answered since); otherwise the dose's status."""
    if confirmation_source is not None:
        return "patient_claim" if confirmation_source == "patient_claim" else "sent_to_family"
    if intake_status == "taken":
        return "recorded" if recorded_here else "taken_other"
    if intake_status == "pending_confirmation":
        return "sent_to_family"
    if intake_status == "skipped":
        return "skipped"
    return "unresolved"


def mostly_occluded(basis: str | None, occluded_share) -> bool:
    return basis == "occluded_only" or (occluded_share is not None and float(occluded_share) >= MOSTLY_OCCLUDED)


def uncertain(basis_samples, score, mostly_covered: bool = False) -> bool:
    """Thin evidence, shown as less reliable like a covered mouth: fewer than MIN_RELIABLE_SAMPLES faces behind the
    result, or a top class below MIN_RELIABLE_SCORE. A mostly covered result is flagged as that instead."""
    if mostly_covered or score is None:
        return False
    return int(basis_samples or 0) < MIN_RELIABLE_SAMPLES or float(score) < MIN_RELIABLE_SCORE


def phase_flags(phases) -> dict | None:
    """The before / during / after breakdown with each phase's `uncertain` flag (its uncovered faces)."""
    if not isinstance(phases, dict):
        return phases
    for name in ("before", "during", "after"):
        phase = phases.get(name)
        if isinstance(phase, dict):
            phase["uncertain"] = uncertain(phase.get("n_unoccluded"), phase.get("score"), bool(phase.get("occluded")))
    return phases


# ── face, voice and words (pure) ──

def face_reading(summary: dict) -> dict | None:
    """A summarize() result as the face branch: its top class with the flags that say how far to trust it."""
    if summary.get("basis") in (None, "none") or summary.get("dominant") is None:
        return None
    covered = mostly_occluded(summary["basis"], summary.get("occluded_share"))
    return {"top": summary["dominant"], "confidence": summary["dominant_score"], "basis": summary["basis"],
            "basis_samples": summary["basis_samples"], "samples": summary["samples"], "mostly_occluded": covered,
            "uncertain": uncertain(summary["basis_samples"], summary["dominant_score"], covered),
            "source": "server_face"}


def snapshot(state, now: float | None = None) -> dict | None:
    """The live dose session's face reading now, as the dose's result will be made from its samples (summarize), or
    None when no face was scored. For a request or an event the robot files: the dose's row comes seconds later."""
    summary = summarize(list(state.emotion_samples), dict(state.emotion_totals), state.last_event,
                        time.monotonic() if now is None else now)
    return face_reading(summary)


def voice_weight(snr_db) -> float:
    """How far a voice reading is trusted, 0..1, by its signal-to-noise ratio (VOICE_SNR_LOW..VOICE_SNR_HIGH dB)."""
    snr = _number(snr_db)
    if snr is None:
        return VOICE_UNKNOWN_WEIGHT
    return max(0.0, min(1.0, (snr - VOICE_SNR_LOW) / (VOICE_SNR_HIGH - VOICE_SNR_LOW)))


def _words_probabilities(label: str) -> dict:
    rest = round((1.0 - WORDS_P) / (len(LABELS) - 1), 4)
    return {name: (WORDS_P if name == label else rest) for name in LABELS}


def robot_branch(value) -> dict | None:
    """The robot's summary of one branch (evidence.emotion.voice or .words, robot app 0.18.4: {n, top, confidence,
    probabilities} over the 7 labels) as {n, probabilities}, or None when it is not that shape."""
    if not isinstance(value, dict):
        return None
    probabilities = voice_labels(value.get("probabilities"))
    if probabilities is None and value.get("top") in LABELS and _number(value.get("confidence")) is not None:
        p = min(1.0, max(0.0, _number(value["confidence"])))
        rest = (1.0 - p) / (len(LABELS) - 1)
        probabilities = {name: (p if name == value["top"] else rest) for name in LABELS}
    if probabilities is None:
        return None
    n = _number(value.get("n"))
    return {"n": int(min(max(n, 1), BRANCH_CAP)) if n is not None else 1, "probabilities": probabilities}


def _pool(parts: list, sources: list) -> dict | None:
    """One branch from (probabilities, count, weight) parts: the weighted mean of their probabilities, its top, and
    its weight (the mean weight per reading; 0 means no reading could be trusted)."""
    n = sum(count for _, count, _ in parts)
    if not n:
        return None
    total = sum(count * weight for _, count, weight in parts)
    if total > 0:
        mean = [sum(count * weight * p[name] for p, count, weight in parts) / total for name in LABELS]
    else:
        mean = [sum(count * p[name] for p, count, _ in parts) / n for name in LABELS]
    top, confidence = _dominant(mean)
    return {"n": n, "top": top, "confidence": round(confidence, 3), "probabilities": _named(mean),
            "weight": round(total / n, 3), "from": sources}


def voice_branch(state, robot: dict | None, since: float) -> dict | None:
    """The voice around the dose: the server's readings since `since`, each weighted by its signal-to-noise ratio,
    and the robot's voice summary."""
    readings = [s for s in getattr(state, "voice_samples", ()) if s[0] >= since]
    parts = [(p, 1, voice_weight(snr)) for _, p, _, snr in readings]
    sources = ["server"] if readings else []
    from_robot = robot_branch((robot or {}).get("voice"))
    if from_robot is not None:
        parts.append((from_robot["probabilities"], from_robot["n"], VOICE_UNKNOWN_WEIGHT))
        sources.append("robot")
    branch = _pool(parts, sources)
    if branch is not None:
        known = [snr for *_, snr in readings if snr is not None]
        branch["snr_db"] = round(sum(known) / len(known), 1) if known else None
    return branch


def words_branch(state, robot: dict | None, since: float) -> dict | None:
    """The words around the dose: the server's reading of each transcript since `since`, and the robot's words
    summary."""
    readings = [s for s in getattr(state, "words_samples", ()) if s[0] >= since]
    parts = [(_words_probabilities(label), 1, 1.0) for _, label in readings]
    sources = ["server"] if readings else []
    from_robot = robot_branch((robot or {}).get("words"))
    if from_robot is not None:
        parts.append((from_robot["probabilities"], from_robot["n"], 1.0))
        sources.append("robot")
    return _pool(parts, sources)


def robot_face(robot) -> dict | None:
    """The robot's own face summary (evidence.emotion: its top over the face frames it scored), kept beside the
    server's for comparison."""
    if not isinstance(robot, dict) or robot.get("top") not in LABELS or _number(robot.get("confidence")) is None:
        return None
    return {"n": int(_number(robot.get("samples")) or 0), "top": robot["top"],
            "confidence": round(_number(robot["confidence"]), 3),
            "fused_samples": int(_number(robot.get("fused_samples")) or 0)}


def _reliable_face(face) -> dict | None:
    if (not isinstance(face, dict) or face.get("top") not in LABELS or _number(face.get("confidence")) is None
            or face.get("uncertain") or face.get("mostly_occluded")):
        return None
    return face


def _branch_p(branch, label: str) -> float:
    probabilities = branch.get("probabilities") if isinstance(branch, dict) else None
    if isinstance(probabilities, dict):
        return _number(probabilities.get(label)) or 0.0
    return (_number(branch.get("confidence")) or 0.0) if isinstance(branch, dict) and branch.get("top") == label \
        else 0.0


def fuse_modalities(face: dict | None, voice: dict | None, words: dict | None) -> dict | None:
    """One mood for the dose from the face (a snapshot or face_reading), the voice and the words (voice_branch,
    words_branch): {"label": one of the 7 labels, "confidence": float | None, "sources": the branches behind it, in
    the order face, voice, words}, or None when no branch has anything to say.

    - The face counts only when reliable (not uncertain, not mostly covered).
    - The label: the words' top when it is a feeling (not neutral) at dose_report.EMOTION_MIN or more; else the
      reliable face's top when it is a feeling at EMOTION_MIN or more; else neutral.
    - The voice never decides, and never alone: it is trusted for sadness only (P(sad) at VOICE_SAD_MIN or more, with
      a signal-to-noise weight above 0), so it can only strengthen a sad that the face or the words found.
    - Agreeing branches strengthen it: confidence = 1 - prod(1 - w * p) over the branches whose reading is the label
      (the face its top's score, the words when they are clear, the voice its P(sad) times its weight).
    - Neutral has no confidence; its sources are the branches that were read and showed no clear feeling."""
    face = _reliable_face(face)
    words = words if isinstance(words, dict) and words.get("top") in LABELS else None
    voice = voice if isinstance(voice, dict) and isinstance(voice.get("probabilities"), dict) else None
    face_p = _number(face["confidence"]) if face else 0.0
    words_p = _branch_p(words, words["top"]) if words else 0.0
    clear_words = words is not None and words["top"] != "neutral" and words_p >= dose_report.EMOTION_MIN
    clear_face = face is not None and face["top"] != "neutral" and face_p >= dose_report.EMOTION_MIN
    voice_w = (voice_weight(voice.get("snr_db")) if _number(voice.get("weight")) is None
               else _number(voice["weight"])) if voice else 0.0
    voice_sad = _branch_p(voice, "sad") if voice else 0.0
    voice_clear = voice is not None and voice_w > 0 and voice_sad >= VOICE_SAD_MIN
    label = words["top"] if clear_words else face["top"] if clear_face else "neutral"
    if label != "neutral":
        agreeing = {}
        if face is not None and face["top"] == label:
            agreeing["face"] = face_p
        if label == "sad" and voice_clear:
            agreeing["voice"] = voice_w * voice_sad
        if clear_words and words["top"] == label:
            agreeing["words"] = words_p
        doubt = 1.0
        for p in agreeing.values():
            doubt *= 1.0 - min(max(p, 0.0), 1.0)
        return {"label": label, "confidence": round(1.0 - doubt, 3), "sources": list(agreeing)}
    sources = [name for name, read in (("face", face is not None), ("voice", voice is not None and voice_w > 0
                                                                          and not voice_clear),
                                       ("words", words is not None)) if read]
    return {"label": "neutral", "confidence": None, "sources": sources} if sources else None


def modalities(state, face: dict | None, now: float | None = None, hear: bool = True) -> dict | None:
    """Every branch of the dose's mood and the fused one: {face, voice, words, robot_face, fused}, or None when there
    is nothing. `face`: the server's face reading (snapshot, face_reading); `hear`: False leaves out the voice and the
    words (the microphone consent is no longer current). The robot's summary is the one filed with the dose
    (MonitorSession.robot_mood)."""
    since = (time.monotonic() if now is None else now) - KEEP_SECONDS
    robot = getattr(state, "robot_mood", None)
    robot = robot if isinstance(robot, dict) else None
    voice = voice_branch(state, robot, since) if hear else None
    words = words_branch(state, robot, since) if hear else None
    by_robot = robot_face(robot)
    if face is None and voice is None and words is None and by_robot is None:
        return None
    return {"face": face, "voice": voice, "words": words, "robot_face": by_robot,
            "fused": fuse_modalities(face, voice, words)}


def chip(value) -> dict | None:
    """The per-dose summary the /today and history rows carry (a JSONB object; asyncpg returns it as text)."""
    if value is None:
        return None
    data = json.loads(value) if isinstance(value, (str, bytes)) else dict(value)
    data["mostly_occluded"] = mostly_occluded(data.get("basis"), data.get("occluded_share"))
    data["uncertain"] = uncertain(data.get("basis_samples"), data.get("score"), data["mostly_occluded"])
    return data


def parse_json(value):
    return json.loads(value) if isinstance(value, (str, bytes)) else value


# The outcomes a per-dose chip ("expression while taking") is shown for: the session recorded the dose, saw it
# taken another way, or sent it to family / the patient claimed it. Not for a dose the session left pending or
# skipped; those results are listed on the Emotion page with their outcome.
CHIP_OUTCOMES = ("recorded", "taken_other", "sent_to_family", "patient_claim")

# Selects the summary of a dose's best result for /today and /history, one with data over none, then the newest.
# Since 16 Nov 2026 (the user: the dashboard showed no emotion for a dose family answered 'not taken') it stays when
# the dose is no longer taken or waiting for family (family answering 'not taken', an undo), with not_taken true, so
# the page marks it. The arguments are SQL expressions for the dose's intk_id, its owner's u_id and its intake_stats.
# `mood` is the mood fused from the face, the voice and the words (fuse_modalities; null before Nov 2026).
CHIP_SQL = """LEFT JOIN LATERAL (
    SELECT jsonb_build_object('dominant', de.dominant, 'score', de.dominant_score,
                              'occluded_share', de.occluded_share, 'basis', de.basis,
                              'basis_samples', de.basis_samples, 'samples', de.samples,
                              'unoccluded_samples', de.unoccluded_samples, 'outcome', de.outcome,
                              'not_taken', {status} NOT IN ('taken', 'pending_confirmation'),
                              'mood', de.modalities->'fused') AS dose_emotion
    FROM dose_emotion de
    WHERE de.intk_id = {intk_id} AND de.u_id = {u_id}
      AND de.outcome IN ({outcomes})
    ORDER BY (de.basis = 'none'), de.created_at DESC
    LIMIT 1) dose_emotion_best ON TRUE"""


def chip_join(intk_id: str, u_id: str, status: str) -> str:
    return CHIP_SQL.format(intk_id=intk_id, u_id=u_id, status=status,
                           outcomes=", ".join(f"'{outcome}'" for outcome in CHIP_OUTCOMES))


# ── writing it (background; never raises) ──

FACTS_SQL = (
    "SELECT i.intake_stats, i.detection_method, "
    "(SELECT dc.source FROM dose_confirmation dc WHERE dc.u_id = i.u_id AND i.intk_id = ANY(dc.intk_ids) "
    "AND dc.created_at >= $3 ORDER BY dc.created_at DESC LIMIT 1) AS confirmation_source, "
    "EXISTS (SELECT 1 FROM monitor_event e WHERE e.session_id = $4::uuid AND e.intk_id = i.intk_id "
    "AND e.outcome = 'taken') AS recorded_here "
    "FROM intake i WHERE i.intk_id = $1 AND i.u_id = $2")

INSERT_SQL = (
    "INSERT INTO dose_emotion (u_id, intk_id, session_id, client_type, scored_by, outcome, intake_status, "
    "detection_method, confirmation_source, session_started_at, resolved_at, samples, unoccluded_samples, "
    "occluded_share, basis, basis_samples, probabilities, dominant, dominant_score, phases, timeline, modalities) "
    "VALUES ($1, $2, $3::uuid, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15, $16, $17::jsonb, $18, $19, "
    "$20::jsonb, $21::jsonb, $22::jsonb) ON CONFLICT (session_id, intk_id) DO NOTHING RETURNING dose_emotion_id")


def _spawn(coro) -> asyncio.Task:
    task = asyncio.get_running_loop().create_task(coro)
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    return task


def _dose_session(state) -> bool:
    return getattr(state, "intk_id", None) is not None and hasattr(state, "emotion_totals")


def note_resolution(state) -> None:
    """The session just resolved its dose (a camera commit, a request to family, a claim): write the result once the
    after-window has passed, unless the session ends first. In memory only; never raises."""
    try:
        if not _dose_session(state) or state.dose_emotion_done:
            return
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return      # a synchronous caller (no event loop): nothing can be written
        if state.dose_emotion_resolved_at is None:
            state.dose_emotion_resolved_at = schedule.current_time()
        if state.dose_emotion_timer is not None:
            return
        end = state.last_event[1] if state.last_event else time.monotonic()
        delay = max(RESOLVE_FLOOR_SECONDS, end + POST_SECONDS + FINALIZE_SLACK - time.monotonic())
        state.dose_emotion_timer = _spawn(_finalize_later(state, delay))
    except Exception:
        log.exception("dose emotion: could not schedule the result of session %s", getattr(state, "session_id", "?"))


def note_resolution_for(u_id: int, intk_ids) -> None:
    """A confirmation request (the robot's, or a patient claim) for doses of this patient: the live session of one
    of them resolved it. Called inside dose_confirmation.create's transaction, so it only touches memory."""
    try:
        from app.services.monitor_service import registry   # monitor_service imports this module

        state = registry.sessions.get(registry.by_user.get(u_id) or "")
        if state is not None and not state.ended and state.intk_id in {int(i) for i in intk_ids}:
            note_resolution(state)
    except Exception:
        log.exception("dose emotion: could not note the confirmation of doses %s", intk_ids)


async def _finalize_later(state, delay: float) -> None:
    await asyncio.sleep(delay)
    await _finalize_pending(state, "resolved")


async def _finalize_pending(state, reason: str) -> bool:
    key = (state.u_id, state.intk_id)
    _pending_results[key] = state
    try:
        return await finalize(state, reason)
    finally:
        if _pending_results.get(key) is state:
            _pending_results.pop(key, None)


def pending_results(u_id: int) -> list:
    """Dose sessions whose result is still being written, for the immediate companion chat."""
    return [state for (owner, _), state in _pending_results.items() if owner == u_id]


def finalize_soon(state, reason: str = "session_end") -> None:
    """The session is ending: write its result now (a pending delayed write is replaced). Never raises."""
    try:
        if not _dose_session(state) or state.dose_emotion_done:
            return
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return      # a synchronous caller (no event loop): nothing can be written
        timer = state.dose_emotion_timer
        if timer is not None and not timer.done():
            timer.cancel()
        state.dose_emotion_timer = _spawn(_finalize_pending(state, reason))
    except Exception:
        log.exception("dose emotion: could not finalize session %s", getattr(state, "session_id", "?"))


async def flush(state, timeout: float = 1.0) -> None:
    """Give the result a bounded chance to reach storage before the robot starts its companion chat.

    A slow write continues in the background; pending_results exposes its existing samples to that chat.
    """
    task = getattr(state, "dose_emotion_timer", None)
    if task is None:
        return
    try:
        await asyncio.wait_for(asyncio.shield(task), timeout)
    except (asyncio.TimeoutError, asyncio.CancelledError):
        if asyncio.current_task().cancelling():
            raise
    except Exception:
        log.exception("dose emotion: could not flush session %s", getattr(state, "session_id", "?"))


def _consent_scopes(state) -> tuple[str, ...]:
    return consent_service.ROBOT_SCOPES if getattr(state, "client_type", None) == "reachy" else ("core",)


async def finalize(state, reason: str) -> bool:
    """Write the session's dose result once (idempotent per session and dose). True when a row was written."""
    if not _dose_session(state) or state.dose_emotion_done:
        return False
    state.dose_emotion_done = True     # before any await: one write per session
    timer = state.dose_emotion_timer
    if timer is not None and timer is not asyncio.current_task() and not timer.done():
        timer.cancel()
    try:
        totals = dict(state.emotion_totals)
        samples = list(state.emotion_samples)
        resolved_at = state.dose_emotion_resolved_at
        if totals["n"] == 0 and resolved_at is None:
            return False    # the camera never scored the patient's face and nothing resolved the dose here
        # The result describes the session up to its last activity (its newest landmark packet or scored face), not
        # up to now: a session swept 10 minutes after its tab closed keeps its frames' timeline and time.
        clock = time.monotonic()
        anchor = min(clock, max([getattr(state, "last_activity_at", clock)] + [sample[0] for sample in samples]))
        summary = summarize(samples, totals, state.last_event, anchor)
        async with get_pool().acquire() as conn:
            # A mood result is stored only while the patient's consent stands (withdrawing it ends the session's
            # requests, so an idle sweep or a pending timer may be what ends the session).
            consents = await consent_service.fetch_state(conn, state.u_id)
            if not all(consent_service.is_current(consents, scope) for scope in _consent_scopes(state)):
                log.info("dose emotion for dose %s (session %s) not written: consent is no longer current",
                         state.intk_id, state.session_id)
                return False
            facts = await conn.fetchrow(FACTS_SQL, state.intk_id, state.u_id, state.started_at, state.session_id)
            if facts is None:
                return False
            outcome = outcome_for(facts["intake_stats"], facts["confirmation_source"], bool(facts["recorded_here"]))
            ended_at = schedule.current_time() - datetime.timedelta(seconds=clock - anchor)
            # The voice and the words come from the robot's microphone: kept only while its consent is current too.
            mood = modalities(state, face_reading(summary), anchor,
                              hear=consent_service.is_current(consents, "robot_microphone"))
            written = await conn.fetchval(
                INSERT_SQL, state.u_id, state.intk_id, state.session_id, state.client_type, summary["scored_by"],
                outcome, facts["intake_stats"], facts["detection_method"], facts["confirmation_source"],
                state.started_at, resolved_at or ended_at, summary["samples"],
                summary["unoccluded_samples"], summary["occluded_share"], summary["basis"], summary["basis_samples"],
                json.dumps(summary["probabilities"]) if summary["probabilities"] else None,
                summary["dominant"], summary["dominant_score"],
                json.dumps(summary["phases"]) if summary["phases"] else None, json.dumps(summary["timeline"]),
                json.dumps(mood) if mood else None)
        if written is not None:
            # No expression class in the log: it is mood data, kept only in the table (export, deletion).
            heard = mood or {}
            log.info("dose emotion for dose %s (session %s, %s): outcome %s, basis %s, %d/%d uncovered samples, "
                     "%d voice and %d words readings", state.intk_id, state.session_id, reason, outcome,
                     summary["basis"], summary["unoccluded_samples"], summary["samples"],
                     (heard.get("voice") or {}).get("n", 0), (heard.get("words") or {}).get("n", 0))
        return written is not None
    except Exception:
        log.exception("dose emotion for dose %s of session %s was not written", getattr(state, "intk_id", None),
                      getattr(state, "session_id", None))
        return False
