"""What the patient's words carry emotionally, for Reachy's body language in a live chat (live_session.py).

On 14 Oct 2026 at 00:00 a patient said 「日希我今天很難過」, 「我孩子都不跟我說話」 and 「日希，你為什麼不愛我」; GPT-Live
answered with warmth and the robot did not move: its expression depended on the delegated backend choosing to call a
gesture tool, and it never did. Expression must not depend on a model's whim, so the relay reads the patient's words
itself, as it screens them for risk (conversation.screen), and tells the robot what to show:

- `detect(text)` -> "sad", "worried", "happy" or None: plain phrases, in Traditional Chinese (the transcript may come
  in either script) or English, with the everyday negations removed first (不難過, 沒什麼好怕的, 不開心 is sadness).
  Nothing subtle: an unclear sentence gets no expression, and the reply's own words are a second chance.
- `reply_tone(text)` -> "sad" or None: GPT-Live's words that show it heard sorrow (辛苦, 受傷, 心疼...), for a sad
  sentence the lexicon missed ("my children never call").
- `POSTURE` maps an affect to the robot's sustained posture (bridge/gestures.py: "concern" or "joy"), and `MOVES` to
  the recorded emotion moves the robot may play once as it answers (the SDK's pollen-robotics/reachy-mini-emotions-
  library; a different one each time, so a long sad chat does not repeat itself).
- `face_kind(face)` -> "sad", "worried", "happy" or None: the camera's reading of the patient's face
  (live_session.patient_face) when it is clear, the rule fuse applies to a face alone (the mood note GPT-Live gets
  before it answers, live_session.MOOD_NOTES, goes through fuse). It never moves the robot.
- `fuse(words, voice, face)` (8 Nov 2026; weighted 16 Nov 2026): one mood for what the patient just said, from the
  words (detect's kind), the voice (services/voice_emotion.py, a speech-emotion model on their own audio) and the
  face. The words decide when they carry a feeling. Otherwise the face and the voice are pooled the way the robot's
  multimodal engine pools its branches (weighted log-linear pooling over the readings that have evidence, their
  weights renormalised), each weighted by how much it can be trusted: the face by how many scored faces it averages
  (FACE_WEIGHT, FACE_FULL_SAMPLES), the voice by its signal-to-noise ratio (VOICE_WEIGHT, VOICE_SNR_MIN_DB,
  VOICE_SNR_FULL_DB). The voice tells only sadness: its other columns are spread evenly (its fear and happiness told
  nothing reliable on Mandarin), and a voice no sadder than chance is left out (its "not sad" told little). The
  pooled top mood counts at FUSED_MIN or more, else the turn is neutral. The voice alone never decides: a pool with
  only the voice in it stays neutral (measured 16 Nov 2026 on the 8 Nov A/B clips: with faint microphone noise the
  model read plain and happy voices as sad at 0.90-0.96 while they still stood 11-25 dB over the floor, so the
  signal-to-noise weight cannot catch it). The voice can only confirm or weigh the face, never contradict it: a
  pooled mood the face itself gives no more than chance (1 in len(MOODS)) leaves the turn neutral, so a face of few
  samples, which weighs little, cannot be outvoted by that voice either.
  Neither the voice nor the face moves the robot.
"""

import math
import re

from app.services.conversation import _traditional

AFFECTS = ("sad", "worried", "happy")
POSTURE = {"sad": "concern", "worried": "concern", "happy": "joy"}
# Recorded emotion moves by affect, in the order they are offered (bridge/reachy_hardware.py plays them without their
# sounds; GPT-Live's voice is the sound). Lengths from the library: downcast1 5.9 s, yes_sad1 5.1 s, understanding1
# 3.9 s, calming1 6.1 s, attentive1 4.3 s, cheerful1 2.8 s, enthusiastic2 3.4 s, success2 2.4 s.
MOVES = {"sad": ("downcast1", "yes_sad1", "understanding1"),
         "worried": ("calming1", "attentive1"),
         "happy": ("cheerful1", "enthusiastic2", "success2")}
# What people say about it, as clear statements (Traditional; English whole words). A match sets the robot's posture
# for the turn, nothing more, so the list may be generous where the words are unmistakable.
WORDS = {
    "sad": ("難過", "傷心", "難受", "心痛", "心碎", "心酸", "想哭", "哭了", "一直哭", "好哭", "孤單", "寂寞", "好孤獨",
            "沒人理", "沒有人理", "不理我", "不跟我說話", "不跟我講話", "不愛我", "不要我", "不想要我", "不喜歡我",
            "拋棄", "被拋棄", "丟下我", "離開我", "過世", "走了以後", "去世", "不在了", "好想他", "好想她", "很想念",
            "委屈", "失望", "沮喪", "憂鬱", "鬱悶", "好累", "累了", "沒意思", "無聊透", "好煩", "心情不好",
            "心情很差", "心情很不好", "不開心", "不快樂", "不高興", "不太開心", "難過死了", "唉",
            "sad", "so sad", "unhappy", "lonely", "alone", "miss him", "miss her", "miss them", "cry", "crying",
            "nobody", "no one talks", "heartbroken", "hurts", "depressed", "down today", "feel down",
            "doesn't love me", "don't love me", "left me", "passed away", "miserable", "upset",
            "don't talk to me", "doesn't talk to me", "won't talk to me", "never call", "never calls",
            "never visit", "never visits", "ignores me", "ignore me", "forgot me", "forgotten me"),
    "worried": ("害怕", "好怕", "很怕", "擔心", "好擔心", "很擔心", "緊張", "好緊張", "不安", "恐怖", "焦慮", "慌",
                "睡不著", "嚇到", "嚇死", "怕死了",
                "scared", "afraid", "worried", "nervous", "anxious", "anxiety", "frightened", "terrified",
                "can't sleep", "panic"),
    "happy": ("開心", "很開心", "好開心", "高興", "快樂", "太好了", "太棒了", "好棒", "好讚", "第一名", "得獎", "得了獎",
              "中獎", "恭喜", "成功了", "考上", "錄取", "通過了", "哈哈", "笑死", "興奮", "幸福", "好幸福", "感謝",
              "謝謝你", "好喜歡", "愛你", "好期待", "太開心", "好高興", "真開心", "好玩",
              "happy", "so happy", "great news", "good news", "won", "first place", "excited", "wonderful",
              "so glad", "love it", "love you", "thank you so much", "amazing", "fantastic", "proud", "haha",
              "lol", "delighted"),
}
# Everyday phrases that are not the feeling: removed before matching, each inside one clause.
NOT_AFFECT = re.compile(
    r"不(用|必|要|會|太|那麼|再|怎麼|是|算|怎麼會)?(難過|傷心|擔心|害怕|怕|緊張|孤單|寂寞|委屈|失望|哭|想哭)"
    r"|(沒|沒有|別|不用|不要|不必|不會|不再)(那麼|這麼|什麼好|什麼)?(難過|傷心|擔心|害怕|怕|緊張|哭|想哭|孤單|寂寞|失望|委屈)"
    r"|沒什麼好(怕|擔心)的|不開心的事|開不開心|難不難過|擔不擔心|怕不怕|快不快樂|高不高興"
    r"|happy to help|not sad|not worried|not scared|don't worry|no worries|nothing to worry|not lonely|not alone")
# What Reachy says when it heard sorrow (GPT-Live's reply): the posture follows even when the patient's own
# sentence had no listed word.
REPLY_SAD = ("辛苦", "受傷", "心疼", "難過", "傷心", "委屈", "很不容易", "抱抱", "陪著您", "陪著你", "陪您", "陪你",
             "孤單", "寂寞", "失落", "沉重",
             "i'm sorry", "so sorry", "that hurts", "must be hard", "that's hard", "painful", "lonely", "heavy",
             "here for you", "here with you")
# The face emotion model's labels (emotion_service.LABELS) that count as an affect, and how sure the reading must be
# (the averaged probability of its top label). Anger, disgust, surprise and neutral give no affect.
FACE_AFFECT = {"sad": "sad", "fear": "worried", "happy": "happy"}
FACE_MIN = 0.5
# The fusion (fuse): the moods it pools over, and how much each reading is trusted (16 Nov 2026, starting values to
# check against stored turns). The face counts FACE_WEIGHT once it averages FACE_FULL_SAMPLES scored faces, a share
# of it for fewer. The voice counts VOICE_WEIGHT once its utterances are VOICE_SNR_FULL_DB over the room's noise floor,
# a share of it down to nothing at VOICE_SNR_MIN_DB (faint noise made the model read plain voices as sad). A reading
# that does not say how many faces or how loud is counted in full. The pooled mood counts at FUSED_MIN or more.
MOODS = ("sad", "worried", "happy", "neutral")
FACE_WEIGHT = 0.5
FACE_FULL_SAMPLES = 10
VOICE_WEIGHT = 0.3
VOICE_SNR_MIN_DB = 10.0
VOICE_SNR_FULL_DB = 20.0
FUSED_MIN = 0.5
POOL_EPS = 1e-6     # a probability of 0 is taken as this (log-linear pooling)
_PUNCTUATION = re.compile(r"(?:[^\w\s]|_)+")
_LATIN = re.compile(r"[a-z]")


def _english(word: str) -> re.Pattern:
    words = [re.escape(part) for part in re.split(r"[\s\-]+", word.replace("'", ""))]
    return re.compile(r"(?<![a-z])" + r"[\s\-]*".join(words) + r"(?![a-z])")


_CHINESE = {kind: [w for w in words if not _LATIN.search(w)] for kind, words in WORDS.items()}
_ENGLISH = {kind: [_english(w) for w in words if _LATIN.search(w)] for kind, words in WORDS.items()}
_REPLY_CHINESE = [w for w in REPLY_SAD if not _LATIN.search(w)]
_REPLY_ENGLISH = [_english(w) for w in REPLY_SAD if _LATIN.search(w)]


def _prepare(text: str) -> tuple[str, str]:
    """(compact, spaced): the words in Traditional Chinese, lower case; compact without spaces, punctuation or the
    phrases that are not the feeling, for the Chinese lists; spaced for the English ones."""
    converted = _traditional(text)
    compact = "".join(NOT_AFFECT.sub("", re.sub(r"\s+", "", part)) for part in _PUNCTUATION.split(converted))
    spaced = NOT_AFFECT.sub("", re.sub(r"\s+", " ", converted.replace("'", "").replace("’", "")))
    return compact, spaced


def detect(text: str) -> str | None:
    """The affect the patient's words show: "sad", "worried", "happy", or None when nothing is clear. Sadness and
    worry come before happiness when a sentence has both (「我很開心但也很擔心」 is worry to answer to)."""
    if not text or not text.strip():
        return None
    compact, spaced = _prepare(text)
    for kind in AFFECTS:
        if any(word in compact for word in _CHINESE[kind]) or any(p.search(spaced) for p in _ENGLISH[kind]):
            return kind
    return None


def reply_tone(text: str) -> str | None:
    """"sad" when Reachy's reply shows it heard sorrow, else None."""
    if not text or not text.strip():
        return None
    compact, spaced = _prepare(text)
    if any(word in compact for word in _REPLY_CHINESE) or any(p.search(spaced) for p in _REPLY_ENGLISH):
        return "sad"
    return None


def face_kind(face: dict | None) -> str | None:
    """The affect a face reading ({top, confidence}) shows clearly: "sad", "worried", "happy", or None."""
    if not isinstance(face, dict):
        return None
    confidence = face.get("confidence")
    if isinstance(confidence, bool) or not isinstance(confidence, (int, float)) or confidence < FACE_MIN:
        return None
    return FACE_AFFECT.get(str(face.get("top") or "").lower())


def _number(value) -> float:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else 0.0


def _measured(value) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _face_moods(face: dict) -> dict | None:
    """A face reading over MOODS: its probabilities (the face model's labels, `probs` or `probabilities`) summed by
    FACE_AFFECT, the rest neutral; or, with only {top, confidence}, the top's mood at that confidence and the rest
    spread evenly. None without either."""
    probs = face.get("probs") or face.get("probabilities")
    moods = dict.fromkeys(MOODS, 0.0)
    if isinstance(probs, dict) and probs:
        for label, value in probs.items():
            moods[FACE_AFFECT.get(str(label).lower(), "neutral")] += max(_number(value), 0.0)
    else:
        top = FACE_AFFECT.get(str(face.get("top") or "").lower(), "neutral")
        confidence = _number(face.get("confidence"))
        if not face.get("top") or not 0.0 < confidence <= 1.0:
            return None
        moods = {mood: confidence if mood == top else (1.0 - confidence) / (len(MOODS) - 1) for mood in MOODS}
    total = sum(moods.values())
    return {mood: value / total for mood, value in moods.items()} if total > 0 else None


def _voice_moods(voice: dict) -> dict | None:
    """A voice reading over MOODS: only its sadness counts, the rest spread evenly over worried, happy and neutral
    (voice_emotion.VOICE_MIN: its fear and happiness told nothing reliable on Mandarin). A voice no sadder than chance
    (P(sad) at most one in len(MOODS)) is no evidence and is left out (None): it caught only 30 % of sad clips and
    read most sad voices as "other", so its "not sad" must not outvote a sad face."""
    probs = voice.get("probs")
    if not isinstance(probs, dict):
        return None
    sad = min(max(_number(probs.get("sad")), 0.0), 1.0)
    if sad <= 1.0 / len(MOODS):
        return None
    rest = (1.0 - sad) / (len(MOODS) - 1)
    return {"sad": sad, "worried": rest, "happy": rest, "neutral": rest}


def face_weight(face: dict) -> float:
    """FACE_WEIGHT, the share of FACE_FULL_SAMPLES the reading averages (`n`; in full when it does not say)."""
    n = _measured(face.get("n"))
    return FACE_WEIGHT * (1.0 if n is None else min(1.0, max(n, 0.0) / FACE_FULL_SAMPLES))


def voice_weight(voice: dict) -> float:
    """VOICE_WEIGHT, the share its signal-to-noise ratio (`snr_db`) gives between VOICE_SNR_MIN_DB (nothing) and
    VOICE_SNR_FULL_DB (in full; in full also when the reading does not say)."""
    snr = _measured(voice.get("snr_db"))
    share = 1.0 if snr is None else (snr - VOICE_SNR_MIN_DB) / (VOICE_SNR_FULL_DB - VOICE_SNR_MIN_DB)
    return VOICE_WEIGHT * min(1.0, max(0.0, share))


def pool(branches: dict) -> tuple[dict | None, dict]:
    """Weighted log-linear pooling (the robot's multimodal/fusion.py): branches {name: (moods over MOODS or None,
    weight)}; a branch without a reading or with no weight is left out and the others' weights renormalised.
    Returns (pooled probabilities over MOODS or None, {name: the normalised weight applied})."""
    present = {name: (moods, weight) for name, (moods, weight) in branches.items() if moods and weight > 0.0}
    if not present:
        return None, {}
    total = sum(weight for _, weight in present.values())
    used = {name: weight / total for name, (_, weight) in present.items()}
    logs = {mood: sum(used[name] * math.log(min(max(moods.get(mood, 0.0), POOL_EPS), 1.0))
                      for name, (moods, _) in present.items()) for mood in MOODS}
    top = max(logs.values())
    weights = {mood: math.exp(value - top) for mood, value in logs.items()}
    total = sum(weights.values())
    return {mood: value / total for mood, value in weights.items()}, used


def fuse(words: str | None, voice: dict | None = None, face: dict | None = None, *,
         voice_alone: bool = False) -> dict:
    """The patient's mood for one utterance or turn: {"label": "sad" | "worried" | "happy" | "neutral",
    "confidence": float | None, "source": "words" | "face" | "voice+face" | None (never the voice alone), "weights": {branch:
    normalised weight used}, "probs": the pooled probabilities over MOODS or None}. A neutral label (nothing clear)
    has no confidence and no source; its weights and probs still say what was pooled.

    words: detect()'s kind for what they said (or None); voice: a voice_emotion reading ({probs, snr_db?}); face: the
    camera's reading ({top, confidence, probs?, n?}). See the module's docstring for the rule. voice_alone: let a
    pool with only the voice in it decide (the opt-in live mood notes of config.LIVE_VOICE_MOOD_NOTES only; the
    stored turn emotion and get_current_emotion never do)."""
    if words in AFFECTS:
        return {"label": words, "confidence": None, "source": "words", "weights": {"words": 1.0}, "probs": None}
    branches = {}
    if isinstance(face, dict):
        branches["face"] = (_face_moods(face), face_weight(face))
    if isinstance(voice, dict):
        branches["voice"] = (_voice_moods(voice), voice_weight(voice))
    probs, used = pool(branches)
    if probs is None:
        return {"label": "neutral", "confidence": None, "source": None, "weights": {}, "probs": None}
    weights = {name: round(weight, 3) for name, weight in used.items()}
    rounded = {mood: round(value, 3) for mood, value in probs.items()}
    label = max(probs, key=probs.get)
    face_moods = branches["face"][0] if "face" in used else None
    # The voice may confirm or weigh the face, never contradict it: pooled with a face that gives the pooled mood no
    # more than chance (a plain or happy face of few samples beside a voice read sad at 0.90-0.96), the turn is
    # neutral (16 Nov 2026 review). The opt-in voice notes (voice_alone) may decide on the voice alone anyway.
    contradicts = (not voice_alone and "voice" in used and face_moods is not None
                   and face_moods.get(label, 0.0) <= 1.0 / len(MOODS))
    if (set(used) == {"voice"} and not voice_alone) or contradicts or label not in AFFECTS or probs[label] < FUSED_MIN:
        return {"label": "neutral", "confidence": None, "source": None, "weights": weights, "probs": rounded}
    source = "voice+face" if len(used) == 2 else next(iter(used))
    return {"label": label, "confidence": rounded[label], "source": source, "weights": weights, "probs": rounded}


def next_move(affect: str, played: list[str]) -> str | None:
    """The recorded move to play for `affect` now: the first of its list not played lately (`played`: the moves
    this chat played, oldest first), else the one played longest ago."""
    options = MOVES.get(affect, ())
    if not options:
        return None
    for move in options:
        if move not in played:
            return move
    return min(options, key=lambda move: max(i for i, name in enumerate(played) if name == move))
