"""The attention gate: is speech near 小慈 meant for it? (plan of 15 Nov 2026, smarter than a wake word)

In a companion live chat GPT-Live used to hear everything once a stretch ran, and it answers whenever it thinks a turn
ended, so it cut into the patient talking with family (a 2025 benchmark measured GPT-4o Realtime answering 91 % of
side conversations). The gate decides at every speech onset the robot reports (its `speech` message) whether the
speech is for 小慈, in this order (HRI: addressee detection; Google's Look and Talk, Alexa's Conversation Mode):

1. name: someone said 小慈, 日希 or "Reachy" (services/side_talk.py's keyword spotter) within NAME_RECENT_SECONDS;
   name_sticky: the utterance a name engaged goes on after the patient's own pauses (engaged speech under
   STICKY_VOICE_SECONDS ago, the name under NAME_CARRY_MAX_SECONDS old, no side talk decided since), in view or not:
   a patient out of view who says 「小慈，」 then 「我剛剛跌倒了，」 then 「現在起不來」 is heard to the end;
2. not in view (16 Nov 2026): every other reason needs the patient's face in the camera now (a frame at most
   LOOK_WINDOW_SECONDS old; look_at finds their face by the identity box, or by the last one for IN_VIEW_HOLD_SECONDS
   after a verified sighting, so one failed identity check with family in the frame does not lose them); without it
   the speech is side talk ("not_in_view"). Before, sticky, follow-up and alone needed no face, so a TV or people off
   camera kept GPT-Live answering, each answer opening the next follow-up. The one exception is a wake chat (the
   robot woke for its name, services/wake.py) until the camera's first sighting of the patient or the chat's first
   pause (AttentionGate.unseen_caller): the caller is out of view by definition, so the rules below decide without a
   face for the caller's exchange. (23 Nov 2026) A verified identity within VERIFIED_VIEW_SECONDS also counts as in
   view with a current packet: server MediaPipe missed faces OpenVINO verified in chat b14fb67c, including hits
   3-3.5 s before speech; without face landmarks this supplies neither yaw nor mouth movement;
3. look: the patient's face in the robot's camera faces it (face_yaw at most LOOK_YAW_MAX) and is close enough (a face
   box at least LOOK_MIN_FACE_WIDTH of the frame wide), in a frame at most LOOK_WINDOW_SECONDS old;
4. sticky: engaged speech went on less than STICKY_VOICE_SECONDS ago (older adults pause mid-sentence), unless the
   patient has turned away while someone else is there;
5. follow-up: inside FOLLOW_UP_SECONDS after 小慈 stopped speaking (FOLLOW_UP_QUESTION_SECONDS after a question),
   unless the patient has turned away (Google's Continued Conversation ends "if you start talking to someone else");
6. alone: no second face for OTHERS_RECENT_SECONDS, so a patient alone (also one with dementia who never looks at
   the robot) is answered whichever way they look;
7. otherwise: side talk.

The mouth (config.LIVE_MOUTH_GATE): look_at also measures how much the patient's lips moved in the landmark packets of
the last MOUTH_WINDOW_SECONDS (Look.mouth). A patient in view whose mouth stayed still (under MOUTH_MOVE_MIN) is not
the one speaking: "on" makes that side talk ("still_mouth", before the look rule), "shadow" (the default until the
threshold is measured) only notes what it would have decided (AttentionGate.mouth_would), "off" measures nothing.

The relay (live_session.LiveRelay) then sends GPT-Live silence instead of side talk, so it never reaches OpenAI, and
a name said during side talk backfills that utterance from AudioRing. The gate itself is pure logic on the relay's
clock: the camera reading comes from look_at, the name times from the relay.
"""

import collections
import logging
import re

from app import config
from app.services import monitor_service, reachy_names

log = logging.getLogger(__name__)

NAME_RECENT_SECONDS = 3.0          # a name this recent makes the next onset engaged
NAME_CARRY_MAX_SECONDS = 15.0      # the utterance a name engaged carries across the patient's pauses this long after
                                   # the name at most (provisional; a TV GPT-Live transcribes never keeps it longer)
IN_VIEW_HOLD_SECONDS = 3.0         # the last identity box still finds the patient this long after a verified
                                   # sighting (an identity check failed meanwhile: identity flicker, family in frame)
VERIFIED_VIEW_SECONDS = 5.0       # a recent identity hit counts as in view even when MediaPipe misses the face
LOOK_YAW_MAX = 0.15                # |yaw| at most this: facing 小慈 (about 20°; provisional, tune in shadow mode)
AVERTED_YAW = 0.35                 # |yaw| at least this: turned away (about 45°)
LOOK_MIN_FACE_WIDTH = 0.09         # the face box at least this share of the frame's width: close enough (~43 px of 480)
LOOK_WINDOW_SECONDS = 1.2          # the camera frame read is at most this old (the companion camera sends 2 a second)
STICKY_VOICE_SECONDS = 2.0         # engaged speech this recent keeps the next onset engaged
FOLLOW_UP_SECONDS = 10.0           # after 小慈 stopped speaking, an answer needs neither name nor look
FOLLOW_UP_QUESTION_SECONDS = 15.0  # ... and this long after a question (older adults take their time)
OTHERS_RECENT_SECONDS = 60.0       # no second face this long: the patient is alone
SIDE_PAUSE_SECONDS = 15.0          # a running stretch in side talk this long pauses (GPT-Live hears only silence)
NAME_BACKFILL_SECONDS = 8.0        # a name backfills at most this much of the utterance it was said in
ONSET_LEAD_SECONDS = 1.0           # the robot reports an onset this late at most (its voice detector, the network)
RING_SECONDS = NAME_BACKFILL_SECONDS + 2.0
MOUTH_WINDOW_SECONDS = 1.5         # the landmark packets whose lip opening Look.mouth compares (about 15 at 10 fps)
MOUTH_MIN_SAMPLES = 3              # fewer patient faces in them: no mouth measure (None)
MOUTH_MOVE_MIN = 0.08              # the lip opening (gap / mouth width) varied less than this: a still mouth
                                   # (provisional, unmeasured on the robot's 480x360 frames: shadow mode first)

# The face's points in a landmark packet are FACE_INDICES = (1, 10, 13, 14, 33, 61, 152, 263, 291)
# (services/landmarks/packets.py): the nose tip is the first, the eyes' outer corners 33 and 263 the 5th and 8th, the
# inner lips 13 and 14 the 3rd and 4th, the mouth's corners 61 and 291 the 6th and 9th.
NOSE, EYE_A, EYE_B = 0, 4, 7
LIP_TOP, LIP_BOTTOM, MOUTH_A, MOUTH_B = 2, 3, 5, 8

ENGAGED, SIDE = "engaged", "side"


def face_yaw(points) -> float | None:
    """How far the face is turned from the camera: (nose x - the eyes' mid x) / the eyes' span, the formula of
    face_recognition_service.get_face_direction on the packet's points. About 0 facing the camera; the sign says which
    way. None for a packet face without its points."""
    try:
        nose, a, b = points[NOSE], points[EYE_A], points[EYE_B]
        span = abs(float(b[0]) - float(a[0]))
        if span <= 1e-6:
            return None
        return (float(nose[0]) - (float(a[0]) + float(b[0])) / 2) / span
    except (IndexError, TypeError, ValueError):
        return None


def mouth_opening(points) -> float | None:
    """How open the lips are: the inner lips' gap / the mouth's width, on the packet's points (as the intake
    detector's mouth_open_ratio). None for a packet face without its points or a mouth of no width."""
    try:
        gap = monitor_service.point_distance(points[LIP_TOP], points[LIP_BOTTOM])
        width = monitor_service.point_distance(points[MOUTH_A], points[MOUTH_B])
        return float(gap) / float(width) if width > 1e-6 else None
    except (IndexError, TypeError, ValueError):
        return None


def mouth_motion(session, box, now: float) -> float | None:
    """How much the face at `box` moved its lips in the session's landmark packets of the last MOUTH_WINDOW_SECONDS
    (monotonic `now`): the largest lip opening minus the smallest (mouth_opening), the face in each packet being the
    one that overlaps `box` by at least 0.2. None with fewer than MOUTH_MIN_SAMPLES such faces."""
    openings = []
    for seq, packet in list(session.packets.items()):
        at = session.packet_times.get(seq)
        if at is None or now - at > MOUTH_WINDOW_SECONDS:
            continue
        faces = [face for face in packet.get("faces") or [] if isinstance(face, dict) and face.get("box")]
        scored = [(monitor_service.overlap(face["box"], box), face) for face in faces]
        best = max(scored, key=lambda pair: pair[0], default=(0.0, None))
        opening = mouth_opening(best[1].get("points")) if best[0] >= 0.2 else None
        if opening is not None:
            openings.append(opening)
    return max(openings) - min(openings) if len(openings) >= MOUTH_MIN_SAMPLES else None


class Look(collections.namedtuple("Look", "faces patient yaw width age others_x mouth", defaults=(None, None))):
    """One camera reading at a speech onset: faces in the frame, whether the patient's face was found, its yaw and
    box width (None without it), the frame's age in seconds, where the other faces are (the mean of their boxes'
    centres across the frame, 0-1; None without any): which way the bystander posture turns, and how much the
    patient's lips moved lately (mouth_motion; None when not measured)."""

    def in_view(self) -> bool:
        """The patient's face is in a frame at most LOOK_WINDOW_SECONDS old."""
        return bool(self.patient) and self.age <= LOOK_WINDOW_SECONDS

    def facing(self) -> bool:
        return (self.patient and self.yaw is not None and abs(self.yaw) <= LOOK_YAW_MAX
                and (self.width or 0.0) >= LOOK_MIN_FACE_WIDTH and self.age <= LOOK_WINDOW_SECONDS)

    def averted(self) -> bool:
        return (self.patient and self.yaw is not None and abs(self.yaw) >= AVERTED_YAW
                and self.age <= LOOK_WINDOW_SECONDS)

    def keeps_following(self) -> bool:
        """No bystander posture for this reading (live_session._footing_due, the user's decision of 17 Nov 2026): the
        patient faces 小慈 (the look rule's face), or theirs is the only face in view, whichever way they look (a
        patient alone who turns their head away talks to nobody in view, and 小慈 goes on following their face)."""
        return self.in_view() and (self.facing() or self.faces == 1)


def look_at(u_id: int, now: float) -> Look | None:
    """The patient's robot monitor session's latest landmark packet (monotonic `now`): how many faces, and the
    patient's face among them, by overlap with the verified identity box (target_box, at least 0.2); else, for
    IN_VIEW_HOLD_SECONDS after a verified sighting (confirmed_at), with the last identity box (last_identity_box: one
    failed identity check clears target_box until the next hit, and with a second face in the frame the patient would
    otherwise count as not in view); else the only face while the patient was verified within live_session's
    camera-first window. With config.LIVE_MOUTH_GATE not off, how much that face moved its lips lately
    (mouth_motion). None without a robot session or a packet (fail closed: not in view)."""
    registry = monitor_service.registry
    session = registry.sessions.get(registry.by_user.get(u_id) or "")
    if session is None or session.ended or session.client_type != "reachy" or session.last_packet is None:
        return None
    packet = session.last_packet
    faces = [face for face in packet.get("faces") or [] if isinstance(face, dict) and face.get("box")]
    seq = packet.get("frame_seq")
    age = now - session.packet_times.get(seq, float("-inf")) if seq is not None else float("inf")
    patient = None
    box = session.target_box
    if not box and session.last_identity_box and session.confirmed_at \
            and now - session.confirmed_at <= IN_VIEW_HOLD_SECONDS:
        box = session.last_identity_box   # a check failed since the last verified sighting: the box it last had
    if box:
        scored = [(monitor_service.overlap(face["box"], box), face) for face in faces]
        best = max(scored, key=lambda pair: pair[0], default=(0.0, None))
        patient = best[1] if best[0] >= 0.2 else None
    if patient is None and len(faces) == 1 and session.confirmed_at and now - session.confirmed_at <= 15.0:
        patient = faces[0]
    others = [float(face["box"][0]) + float(face["box"][2]) / 2 for face in faces if face is not patient]
    others_x = sum(others) / len(others) if others else None
    if patient is None:
        if session.confirmed_at and now - session.confirmed_at <= VERIFIED_VIEW_SECONDS:
            box = session.target_box or session.last_identity_box
            return Look(len(faces) + 1, True, None, float(box[2]) if box else None, age, others_x)
        return Look(len(faces), False, None, None, age, others_x)
    mouth = mouth_motion(session, patient["box"], now) if config.LIVE_MOUTH_GATE != "off" else None
    return Look(len(faces), True, face_yaw(patient.get("points")), float(patient["box"][2]), age, others_x, mouth)


# Which way the robot's head turns for a face on the right of the camera image: provisional until measured on the
# robot (the plan's Phase 0: is the image mirrored relative to a positive head yaw?)
FOOTING_SIDE_SIGN = -1


def footing_side(look: Look | None) -> int:
    """The bystander posture's side (-1, 0, 1) toward the other faces; 0 when they are near the middle or unknown."""
    if look is None or look.others_x is None or abs(look.others_x - 0.5) < 0.08:
        return 0
    return FOOTING_SIDE_SIGN * (1 if look.others_x > 0.5 else -1)


# The names, as SenseVoice writes them (services/reachy_names.py, the one list tool_intents and current_time read
# too): what confirms the keyword spotter, which also fires on true sound-alikes (小詞典 xiǎo cí, 消磁, 日系, "Richie";
# measured 15 Nov 2026). 日希 came back as 日西 and 日息, so every rì xī it may write counts (RI_XI); never 小词 / 日系
# (xì) / 日期 (qī). "Richie" cannot be told from "Reachy". "Reachy Mini" came back as 'Richi Min', 'Regy Min' and
# 'Rachie many' (16 Nov 2026): its Reachy form is the name. A Latin form counts as a whole word, also right before a
# Chinese character ('Rachie你在吗').
NAME_FORMS = re.compile(rf"{reachy_names.ZH}|{reachy_names.RI_XI}|{reachy_names.EN_WORD}", re.IGNORECASE)
# A call that sounds like 小慈 (reachy_names' "The sound of 小慈", measured on the user's own voice on 17 Nov 2026):
# at the utterance's start, after greetings, 小 / 晓 / 曉 / 筱 (or a Latin x / xiao) and one ci, chi or che syllable,
# with a few stray Latin letters around them as SenseVoice writes them ('小ia池', 'Xiao次i'), then punctuation,
# 你 / 妳 / 您, 拜 / 掰 or the end. The call said twice counts as one (「小次小次」, 「小次，小次」: review of 17 Nov 2026,
# a quick second call after no answer): the boundary is read after the last call. Read only after the spotter heard
# SOUND_WORD in the utterance (confirm_name, gpt_live_call, wake.has_request); group 1 is the call(s) as written.
# The user's own spellings (reachy_names.USER_CALLS, 7 Dec 2026) are the second way, group 2: whatever follows them,
# except a word they begin (USER_CALL_NOT) or the same call again that does (「小池小池塘」)
_CALL_PUNCT = r"，,。.！!？?、；;：:…~～\s"
_CALL_LEAD = r"喂|嘿|嗨|欸|诶|誒|哎呀|哎|唉|啊|呀|嗯|喔|哦|噢|呃|哈啰|哈囉|哈喽|哈嘍|你好|hello|hi|hey"
_SOUND_NAME = (rf"(?:[{reachy_names.XIAO}]|{reachy_names.LATIN_XIAO})[a-z]{{0,3}}"
               rf"(?:[{reachy_names.SOUND_SYLLABLES}]|{reachy_names.LATIN_SYLLABLE})[a-z]{{0,2}}")
_USER_CALL = "|".join(reachy_names.USER_CALLS)
SOUND_CALL = re.compile(
    rf"^[{_CALL_PUNCT}]*(?:(?:{_CALL_LEAD})[{_CALL_PUNCT}]*)*"
    rf"(?:({_SOUND_NAME}(?:[{_CALL_PUNCT}]*{_SOUND_NAME})*)"
    rf"(?=[{_CALL_PUNCT}你妳您拜掰]|$)"
    rf"|((?:{_USER_CALL})(?:[{_CALL_PUNCT}]*(?:{_USER_CALL}))*)"
    rf"(?![{_CALL_PUNCT}]*(?:{_USER_CALL})|[{reachy_names.USER_CALL_NOT}]))", re.IGNORECASE)
SOUND_WORD = "小慈"   # the spotter's word (side_talk.KEYWORDS' label) whose transcript may confirm by sound
# A name of the strict list in call position in GPT-Live's transcript of a named utterance (live_session's second
# confirm, 16 Nov 2026): at the start of the utterance, or followed by a comma or a question mark (「小慈你會聽到我嗎」,
# 「你好，瑞奇？」), never inside a sentence about something else
GPT_LIVE_CALL = re.compile(rf"^[\W_]*({NAME_FORMS.pattern})|({NAME_FORMS.pattern})\s*[，,、？?]", re.IGNORECASE)
# What SenseVoice wrote where a name would be, for the log of a name it rejected (config.LIVE_VOICE_TEST only): the
# first two Chinese characters of the utterance, else the two before its first comma or question mark (「小次你会…」
# gives 小次); never more of the words (services/side_talk.py: side-talk words are never logged)
CALL_CANDIDATE = re.compile(r"^[\W_]*([㐀-鿿]{2})|([㐀-鿿]{2})\s*[，,、？?]")


def simplified(text: str) -> str:
    """The text in Simplified Chinese (zhconv), as SenseVoice writes it; unchanged without zhconv."""
    try:
        from zhconv import convert

        return convert(text, "zh-cn")
    except Exception:
        return text


def has_name(text: str) -> bool:
    """Whether a transcript (either script) names 小慈, 日希 or Reachy (Reachy Mini too) by the strict list (NAME_FORMS):
    a name the spotter missed, and the confirm step's first rule."""
    if not text:
        return False
    return NAME_FORMS.search(simplified(text)) is not None


def sound_call(text: str) -> str | None:
    """The call that sounds like 小慈 at the start of a transcript (SOUND_CALL, read as Simplified), as written; else
    None."""
    found = SOUND_CALL.search(simplified(text or "").strip())
    return (found.group(1) or found.group(2)) if found is not None else None


def confirm_name(text: str, word: str | None) -> tuple[str, str] | None:
    """The confirm step of a name the keyword spotter heard in an utterance (`word`, its label), on SenseVoice's
    transcript of it: the chat's listener (live_session._on_side_segment) and the wake call (wake.confirm). (form,
    how): how is "list" for a form of the strict list anywhere (has_name), "sound" for a call that sounds like 小慈 when
    the spotter heard 小慈 (sound_call); None: a sound-alike."""
    if not text:
        return None
    found = NAME_FORMS.search(simplified(text))
    if found is not None:
        return found.group(0), "list"
    sound = sound_call(text) if word == SOUND_WORD else None
    return (sound, "sound") if sound is not None else None


def gpt_live_call(text: str, word: str | None) -> tuple[str, str] | None:
    """The name in call position in GPT-Live's transcript of a named utterance (live_session's second confirm), read as
    Simplified: (form, how) with how "list" for a form of the strict list (GPT_LIVE_CALL), "sound" for a call that
    sounds like 小慈 when the spotter heard 小慈 (sound_call: also 小刺, how GPT-Live wrote this user's 小慈); else
    None."""
    text = simplified(text or "")
    found = GPT_LIVE_CALL.search(text)
    if found is not None:
        return found.group(1) or found.group(2), "list"
    sound = sound_call(text) if word == SOUND_WORD else None
    return (sound, "sound") if sound is not None else None


def call_candidate(text: str) -> str | None:
    """The two characters SenseVoice wrote in call position (CALL_CANDIDATE), for the log of a rejected name; None
    when it wrote no two Chinese characters there."""
    found = CALL_CANDIDATE.search(text or "")
    return (found.group(1) or found.group(2)) if found is not None else None


class AudioRing:
    """The last RING_SECONDS of microphone frames, with the relay's clock at each: what a name backfills."""

    def __init__(self, seconds: float = RING_SECONDS):
        self.seconds = seconds
        self._frames: collections.deque = collections.deque()

    def add(self, now: float, pcm: bytes) -> None:
        self._frames.append((now, pcm))
        while self._frames and now - self._frames[0][0] > self.seconds:
            self._frames.popleft()

    def since(self, start: float) -> list[bytes]:
        return [pcm for at, pcm in self._frames if at >= start]

    def clear(self) -> None:
        self._frames.clear()


class AttentionGate:
    """The decision at each onset (module docstring) and its counts. state: ENGAGED or SIDE (side talk, and before the
    first decision). Pure: the relay passes the clock, the camera reading and whether 小慈 is speaking. mouth: the
    mouth check's mode (config.LIVE_MOUTH_GATE: off, shadow or on); mouth_would: in shadow mode, "still_mouth" when
    the last decision engaged a patient whose mouth stayed still (what "on" would have made side talk), else None.
    name_carry: a name engaged the gate and no side talk was decided since (the name_sticky rule).
    unseen_caller: a wake chat until the camera's first sighting of the patient, the chat's first pause, the wake's
    time limit or the switch going off (services/wake.py; the relay sets and clears it, LiveRelay._end_waiver): the
    patient out of view is no reason for side talk, so the rules after not_in_view (sticky, follow-up, alone) decide
    as before the face rule of 16 Nov 2026."""

    def __init__(self, now: float, mouth: str = "off"):
        self.mouth = mouth
        self.unseen_caller = False
        self.mouth_would: str | None = None
        self.state, self.reason, self.since = SIDE, "start", now
        self.name_at = float("-inf")
        self.name_carry = False
        self.others_at = float("-inf")
        self.engaged_voice_at = float("-inf")
        self.reply_ended_at: float | None = None
        self.reply_question = False
        self.counts: collections.Counter = collections.Counter()
        self.side_seconds = 0.0
        self.backfills = 0
        self.suppressed = 0
        self.false_names = 0

    def observe(self, look: Look | None, now: float) -> None:
        if look is not None and look.faces >= 2 and look.age <= LOOK_WINDOW_SECONDS:
            self.others_at = now

    def alone(self, now: float) -> bool:
        return now - self.others_at > OTHERS_RECENT_SECONDS

    def reply_ended(self, now: float, question: bool) -> None:
        """小慈 stopped speaking (GPT-Live's reply, or its own opening line): the follow-up window opens."""
        self.reply_ended_at, self.reply_question = now, question

    def heard_name(self, now: float) -> None:
        self.name_at = now

    def voice(self, now: float) -> None:
        """Engaged speech goes on (GPT-Live's transcript of the patient): the sticky window counts from it."""
        if self.state == ENGAGED:
            self.engaged_voice_at = now

    def decide(self, now: float, look: Look | None, *, name: bool = True) -> tuple[str, str]:
        """(state, reason) for an onset now; `name` False leaves a recent name and its carry out (its transcript did
        not hold one). Moves the gate to that state."""
        self.observe(look, now)
        alone = self.alone(now)
        averted = look is not None and look.averted()
        still = look is not None and look.mouth is not None and look.mouth < MOUTH_MOVE_MIN
        in_view = look is not None and look.in_view()
        self.mouth_would = None
        if name and now - self.name_at <= NAME_RECENT_SECONDS:
            decision = (ENGAGED, "name")
        elif (name and self.state == ENGAGED and self.name_carry
              and now - self.engaged_voice_at <= STICKY_VOICE_SECONDS and now - self.name_at <= NAME_CARRY_MAX_SECONDS):
            decision = (ENGAGED, "name_sticky")   # the named utterance goes on after a pause, out of view too
        elif not in_view and not self.unseen_caller:
            decision = (SIDE, "not_in_view")
        elif still and self.mouth == "on":
            decision = (SIDE, "still_mouth")
        elif in_view and look.facing():
            decision = (ENGAGED, "look")
        elif now - self.engaged_voice_at <= STICKY_VOICE_SECONDS and not (averted and not alone):
            decision = (ENGAGED, "sticky")
        elif self.reply_ended_at is not None and not averted and now - self.reply_ended_at <= (
                FOLLOW_UP_QUESTION_SECONDS if self.reply_question else FOLLOW_UP_SECONDS):
            decision = (ENGAGED, "followup")
        elif alone:
            decision = (ENGAGED, "alone")
        else:
            decision = (SIDE, "averted" if averted else "others")
        if still and self.mouth == "shadow" and decision[0] == ENGAGED and decision[1] not in ("name", "name_sticky"):
            self.mouth_would = "still_mouth"
        self.move(now, *decision)
        return decision

    def move(self, now: float, state: str, reason: str) -> None:
        """Move the gate to `state` for `reason` (decide, or the relay: a name heard in side talk, below_floor). A
        name starts its carry (name_carry), any side talk ends it."""
        if self.state == SIDE and state != SIDE:
            self.side_seconds += max(0.0, now - self.since)
        if state != self.state:
            self.since = now
        if reason == "name":
            self.name_carry = True
        elif state == SIDE:
            self.name_carry = False
        if state == ENGAGED:
            self.engaged_voice_at = now
        self.state, self.reason = state, reason
        self.counts[reason] += 1

    def side_for(self, now: float) -> float:
        return now - self.since if self.state == SIDE else 0.0

    def summary(self, now: float) -> dict:
        side = self.side_seconds + self.side_for(now)
        return {"decisions": dict(self.counts), "side_seconds": round(side, 1), "backfills": self.backfills,
                "suppressed": self.suppressed, "false_names": self.false_names}
