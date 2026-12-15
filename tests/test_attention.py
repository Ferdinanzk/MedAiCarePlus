"""The attention gate's pure logic (services/attention.py, plan of 15 Nov 2026): the head turn from a landmark packet's
face points, the decision at a speech onset (name and its carry, not in view, look, sticky, follow-up, alone, side
talk), the patient's face in the camera reading, the mouth's movement and its check (16 Nov 2026), the names a
transcript confirms, and the audio ring a name backfills from."""

import re
import types

import pytest

from app import config
from app.services import attention, monitor_service
from app.services.attention import ENGAGED, SIDE, AttentionGate, AudioRing, Look


def _points(nose_x: float, left: float = 0.40, right: float = 0.60) -> list:
    """A packet face's 9 points (FACE_INDICES order): the nose tip first, the eyes' outer corners 5th and 8th."""
    points = [[0.5, 0.5] for _ in range(9)]
    points[attention.NOSE] = [nose_x, 0.55]
    points[attention.EYE_A] = [left, 0.45]
    points[attention.EYE_B] = [right, 0.45]
    return points


FACING = Look(faces=2, patient=True, yaw=0.02, width=0.20, age=0.2)
TURNED = Look(faces=2, patient=True, yaw=0.50, width=0.20, age=0.2)
SIDEWAYS = Look(faces=2, patient=True, yaw=0.25, width=0.20, age=0.2)   # neither facing nor turned away
ALONE = Look(faces=1, patient=True, yaw=0.25, width=0.20, age=0.2)


def test_face_yaw_is_zero_facing_the_camera_and_grows_as_the_head_turns():
    assert attention.face_yaw(_points(0.50)) == pytest.approx(0.0)
    assert attention.face_yaw(_points(0.53)) == pytest.approx(0.15)
    assert attention.face_yaw(_points(0.43)) == pytest.approx(-0.35)
    assert attention.face_yaw(_points(0.5, 0.5, 0.5)) is None    # no eye span
    assert attention.face_yaw([[0.5, 0.5]]) is None               # not a packet face
    assert attention.face_yaw(None) is None


def test_facing_needs_a_close_recent_patient_face_turned_less_than_look_yaw_max():
    assert FACING.facing() and not FACING.averted()
    assert TURNED.averted() and not TURNED.facing()
    assert not SIDEWAYS.facing() and not SIDEWAYS.averted()
    assert not FACING._replace(width=0.05).facing()               # too far away
    assert not FACING._replace(age=2.0).facing()                  # an old frame
    assert not FACING._replace(patient=False, yaw=None).facing()  # someone else's face


def test_no_bystander_posture_while_the_patient_faces_xiaoci_or_is_alone_in_view():
    """What keeps 小慈 following the patient's face (live_session._footing_due, the user's decision of 17 Nov 2026):
    facing it with others around, or alone in view whichever way they look; never someone else's face or an old
    frame."""
    assert FACING.keeps_following()                                            # others around, facing 小慈
    assert ALONE.keeps_following()                                             # alone, a little to the side
    assert ALONE._replace(yaw=0.50).keeps_following()                          # alone, head turned away
    assert not SIDEWAYS.keeps_following() and not TURNED.keeps_following()     # someone else is in view too
    assert not ALONE._replace(age=2.0).keeps_following()                       # an old frame
    assert not Look(faces=1, patient=False, yaw=None, width=None, age=0.2).keeps_following()   # not the patient
    assert not Look(faces=0, patient=False, yaw=None, width=None, age=0.2).keeps_following()   # nobody in view


def test_side_talk_is_the_answer_when_nothing_says_the_speech_is_for_xiaoci():
    gate = AttentionGate(0.0)
    assert gate.decide(100.0, SIDEWAYS) == (SIDE, "others")
    assert gate.decide(103.0, TURNED) == (SIDE, "averted")
    assert gate.state == SIDE


def test_each_reason_to_answer_in_its_order():
    gate = AttentionGate(0.0)
    gate.heard_name(99.0)
    assert gate.decide(100.0, TURNED) == (ENGAGED, "name")         # a name wins even turned away
    gate = AttentionGate(0.0)
    assert gate.decide(100.0, FACING) == (ENGAGED, "look")
    assert gate.decide(101.0, SIDEWAYS) == (ENGAGED, "sticky")     # engaged speech 1 s ago: a pause mid-sentence
    assert gate.decide(101.5, TURNED) == (SIDE, "averted")         # ... unless they turned to someone else


def test_the_follow_up_window_is_longer_after_a_question_and_ends_when_they_turn_away():
    gate = AttentionGate(0.0)
    gate.reply_ended(100.0, question=False)
    assert gate.decide(109.0, SIDEWAYS) == (ENGAGED, "followup")
    gate = AttentionGate(0.0)
    gate.reply_ended(100.0, question=False)
    assert gate.decide(111.0, SIDEWAYS) == (SIDE, "others")
    gate = AttentionGate(0.0)
    gate.reply_ended(100.0, question=True)
    assert gate.decide(114.0, SIDEWAYS) == (ENGAGED, "followup")
    gate = AttentionGate(0.0)
    gate.reply_ended(100.0, question=True)
    assert gate.decide(105.0, TURNED) == (SIDE, "averted")


def test_a_patient_alone_is_answered_whichever_way_they_look():
    gate = AttentionGate(0.0)
    assert gate.decide(100.0, ALONE) == (ENGAGED, "alone")
    gate = AttentionGate(0.0)
    assert gate.decide(100.0, ALONE._replace(yaw=0.6)) == (ENGAGED, "alone")   # alone, turned away
    gate = AttentionGate(0.0)
    gate.observe(SIDEWAYS, 100.0)                                 # a second face 59 s ago: not alone yet
    assert gate.decide(159.0, ALONE) == (SIDE, "others")
    assert gate.decide(161.0 + attention.STICKY_VOICE_SECONDS, ALONE) == (ENGAGED, "alone")


def test_an_averted_patient_is_side_talk_when_another_face_was_seen_recently():
    gate = AttentionGate(0.0)
    gate.observe(SIDEWAYS, 100.0)                                 # the other face has since left the frame
    now = 100.0 + attention.OTHERS_RECENT_SECONDS - 1.0
    assert gate.decide(now, ALONE._replace(yaw=0.6)) == (SIDE, "averted")


NOBODY = Look(faces=0, patient=False, yaw=None, width=None, age=0.2)
SOMEONE_ELSE = Look(faces=1, patient=False, yaw=None, width=None, age=0.2)


@pytest.mark.parametrize("look", [None, NOBODY, SOMEONE_ELSE, FACING._replace(age=2.0), ALONE._replace(age=2.0)],
                         ids=["no_reading", "no_face", "someone_else", "old_frame", "old_frame_alone"])
def test_without_the_patients_face_in_view_only_their_name_engages(look):
    """16 Nov 2026: sticky, follow-up and alone needed no face, so a TV or people off camera kept GPT-Live answering
    (chat ea985c1f: 7 of 8 engaged onsets had faces 0)."""
    gate = AttentionGate(0.0)
    assert gate.decide(100.0, look) == (SIDE, "not_in_view")              # alone: nobody else ever seen
    gate = AttentionGate(0.0)
    assert gate.decide(100.0, FACING) == (ENGAGED, "look")
    assert gate.decide(101.0, look) == (SIDE, "not_in_view")              # engaged speech 1 s ago: no sticky
    gate = AttentionGate(0.0)
    gate.reply_ended(100.0, question=True)
    assert gate.decide(101.0, look) == (SIDE, "not_in_view")              # inside the follow-up window
    gate = AttentionGate(0.0)
    gate.heard_name(99.5)
    assert gate.decide(100.0, look) == (ENGAGED, "name")                  # the name needs no face


def test_a_name_carries_its_utterance_across_the_patients_pauses_out_of_view():
    """Review of 16 Nov 2026: out of view, a name engaged the gate for NAME_RECENT_SECONDS only, so after a pause the
    rest of 「小慈，」 「我剛剛跌倒了，」 「現在起不來」 was side talk and reached GPT-Live as silence."""
    gate = AttentionGate(0.0)
    gate.heard_name(100.0)
    assert gate.decide(100.2, None) == (ENGAGED, "name")
    gate.voice(102.5)                                             # GPT-Live's transcript: engaged speech goes on
    assert gate.decide(103.5, None) == (ENGAGED, "name_sticky")   # the name is 3.5 s old, the patient out of view
    gate.voice(105.0)
    assert gate.decide(106.0, NOBODY) == (ENGAGED, "name_sticky")
    assert gate.decide(108.5, None) == (SIDE, "not_in_view")      # a pause over STICKY_VOICE_SECONDS ends it
    gate.voice(109.0)                                             # (side talk: no engaged speech)
    assert gate.decide(109.5, None) == (SIDE, "not_in_view") and not gate.name_carry


def test_a_name_carries_at_most_name_carry_max_seconds_and_never_after_a_sound_alike():
    gate = AttentionGate(0.0)
    gate.heard_name(100.0)
    gate.decide(100.2, None)
    last = 100.0 + attention.NAME_CARRY_MAX_SECONDS
    for at in range(101, int(last)):                              # talk on and on (a TV GPT-Live transcribes)
        gate.voice(float(at))
    assert gate.decide(last - 0.5, None) == (ENGAGED, "name_sticky")
    gate.voice(last + 0.2)
    assert gate.decide(last + 0.5, None) == (SIDE, "not_in_view")
    gate = AttentionGate(0.0)
    gate.heard_name(100.0)
    gate.decide(100.2, None)
    gate.voice(101.0)
    gate.name_at = float("-inf")                                  # its transcript held no name form (live_session)
    assert gate.decide(101.5, None, name=False) == (SIDE, "not_in_view")


def test_a_look_in_between_keeps_the_names_carry_and_any_side_talk_ends_it():
    gate = AttentionGate(0.0)
    gate.heard_name(100.0)
    gate.decide(100.2, None)
    assert gate.decide(103.5, FACING) == (ENGAGED, "look")        # they turn to 小慈 for a moment
    assert gate.decide(104.5, None) == (ENGAGED, "name_sticky")   # and out of view again, still talking
    gate = AttentionGate(0.0)
    gate.heard_name(100.0)
    gate.decide(100.2, None)
    gate.move(103.2, SIDE, "below_floor")                         # side talk decided (the energy check)
    assert gate.decide(103.5, FACING) == (ENGAGED, "look")
    assert gate.decide(104.5, None) == (SIDE, "not_in_view")


def test_look_at_keeps_the_patient_for_a_moment_after_one_failed_identity_check(monkeypatch):
    """Review of 16 Nov 2026: one failed identity check clears target_box until the next hit, and with family in the
    frame the patient then counted as not in view: their answer reached GPT-Live as silence."""
    box = [0.4, 0.3, 0.2, 0.3]
    session = _session([0.1] * 3, now=50.0, other=True)          # the patient and a second face, the last at 50 s
    session.target_box, session.confirmed_at = None, 49.0         # a check failed after a verified sighting at 49 s
    registry = types.SimpleNamespace(sessions={"s1": session}, by_user={7: "s1"})
    monkeypatch.setattr(monitor_service, "registry", registry)
    monkeypatch.setattr(config, "LIVE_MOUTH_GATE", "off")
    look = attention.look_at(7, 50.0)
    assert (look.faces, look.width) == (2, box[2]) and look.in_view()   # found by the last identity box
    assert AttentionGate(0.0).decide(50.0, look) == (ENGAGED, "look")
    session.confirmed_at = 50.0 - attention.IN_VIEW_HOLD_SECONDS - 0.1  # no verified sighting for over 3 s
    look = attention.look_at(7, 50.0)
    assert look.in_view() and look.yaw is None                   # identity still counts for 5 s (23 Nov 2026)
    assert AttentionGate(0.0).decide(50.0, look) == (SIDE, "others")
    session.confirmed_at = 50.0 - attention.VERIFIED_VIEW_SECONDS - 0.1
    assert AttentionGate(0.0).decide(50.0, attention.look_at(7, 50.0)) == (SIDE, "not_in_view")
    session.confirmed_at, session.last_packet = 49.0, None        # no camera reading at all: fail closed
    assert attention.look_at(7, 50.0) is None


@pytest.mark.parametrize("since", [2.0, 3.5, 5.0])
@pytest.mark.parametrize("boxes", ["target", "last", "neither"])
def test_a_recent_identity_hit_keeps_a_lone_patient_in_view_without_mediapipe(monkeypatch, since, boxes):
    """23 Nov 2026: OpenVINO verified the lone patient while MediaPipe saw no face; no invented yaw or mouth
    movement, and no bystander posture. The last identity hit can be older than the 3 s box overlap hold."""
    session = _session([None], now=100.0)
    session.confirmed_at = 100.0 - since
    if boxes != "target":
        session.target_box = None
    if boxes == "neither":
        session.last_identity_box = None
    monkeypatch.setattr(monitor_service, "registry", types.SimpleNamespace(sessions={"s1": session}, by_user={7: "s1"}))
    look = attention.look_at(7, 100.0)
    assert look.in_view() and look.faces == 1 and look.keeps_following()
    assert look.width == (None if boxes == "neither" else 0.2)
    assert look.yaw is None and look.mouth is None and look.others_x is None
    assert not look.facing() and not look.averted()
    assert AttentionGate(0.0, mouth="on").decide(100.0, look) == (ENGAGED, "alone")
    gate = AttentionGate(0.0)
    gate.observe(SIDEWAYS, 100.0 - attention.OTHERS_RECENT_SECONDS + 1.0)
    assert gate.decide(100.0, look) == (SIDE, "others")


@pytest.mark.parametrize("confirmed_at, packet_at", [(94.0, 100.0), (0.0, 100.0), (None, 100.0),
                                                       (98.0, 100.0 - attention.LOOK_WINDOW_SECONDS - 0.1)])
def test_identity_only_view_needs_a_recent_verified_hit_and_a_fresh_packet(monkeypatch, confirmed_at, packet_at):
    session = _session([None], now=packet_at)
    session.confirmed_at = confirmed_at
    monkeypatch.setattr(monitor_service, "registry", types.SimpleNamespace(sessions={"s1": session}, by_user={7: "s1"}))
    look = attention.look_at(7, 100.0)
    assert not look.in_view() and not look.keeps_following()
    assert AttentionGate(0.0).decide(100.0, look) == (SIDE, "not_in_view")


def test_identity_only_view_counts_every_unmatched_mediapipe_face_as_someone_else(monkeypatch):
    session = _session([None], now=100.0, other=True)
    session.last_packet["faces"].append({"box": [0.8, 0.0, 0.1, 0.1], "points": _points(0.5)})
    session.confirmed_at = 98.0
    monkeypatch.setattr(monitor_service, "registry", types.SimpleNamespace(sessions={"s1": session}, by_user={7: "s1"}))
    look = attention.look_at(7, 100.0)
    assert look.in_view() and look.faces == 3 and look.others_x == pytest.approx(0.45)
    assert not look.keeps_following() and look.yaw is None and look.mouth is None
    assert AttentionGate(0.0).decide(100.0, look) == (SIDE, "others")


def test_the_mouth_check_on_makes_a_patient_whose_lips_stayed_still_side_talk():
    gate = AttentionGate(0.0, mouth="on")
    assert gate.decide(100.0, FACING._replace(mouth=0.01)) == (SIDE, "still_mouth")   # facing, but not speaking
    assert gate.decide(110.0, FACING._replace(mouth=0.15)) == (ENGAGED, "look")
    assert gate.decide(111.0, ALONE._replace(mouth=None)) == (ENGAGED, "sticky")      # not measured: as before
    gate = AttentionGate(0.0, mouth="on")
    assert gate.decide(100.0, ALONE._replace(mouth=None)) == (ENGAGED, "alone")
    gate = AttentionGate(0.0, mouth="on")
    gate.heard_name(99.5)
    assert gate.decide(100.0, FACING._replace(mouth=0.0)) == (ENGAGED, "name")        # the name needs no lips
    assert gate.mouth_would is None


@pytest.mark.parametrize("mode", ["shadow", "off"])
def test_the_mouth_check_in_shadow_or_off_changes_no_decision(mode):
    gate = AttentionGate(0.0, mouth=mode)
    assert gate.decide(100.0, FACING._replace(mouth=0.01)) == (ENGAGED, "look")
    assert gate.mouth_would == ("still_mouth" if mode == "shadow" else None)   # what "on" would have decided
    assert gate.decide(110.0, FACING._replace(mouth=0.2)) == (ENGAGED, "look") and gate.mouth_would is None
    assert gate.decide(130.0, TURNED._replace(mouth=0.01)) == (SIDE, "averted") and gate.mouth_would is None


def _mouth_points(opening: float) -> list:
    """A packet face's 9 points with the inner lips `opening` mouth widths apart (the corners 0.1 apart)."""
    points = _points(0.5)
    points[attention.MOUTH_A], points[attention.MOUTH_B] = [0.45, 0.7], [0.55, 0.7]
    points[attention.LIP_TOP], points[attention.LIP_BOTTOM] = [0.5, 0.7], [0.5, 0.7 + 0.1 * opening]
    return points


def _session(openings, step=0.1, now=10.0, box=(0.4, 0.3, 0.2, 0.3), other=False):
    """A robot monitor session whose landmark packets (one per `step` s, the last at `now`) hold the patient's face at
    `box` with these lip openings (None: no face), and with `other` a second face far from it."""
    packets, times = {}, {}
    for index, opening in enumerate(openings):
        seq = index + 1
        faces = [] if opening is None else [{"box": list(box), "points": _mouth_points(opening)}]
        if other:
            faces.append({"box": [0.0, 0.0, 0.1, 0.1], "points": _mouth_points(0.9 if index % 2 else 0.0)})
        packets[seq] = {"frame_seq": seq, "faces": faces}
        times[seq] = now - (len(openings) - index - 1) * step
    return types.SimpleNamespace(packets=packets, packet_times=times, last_packet=packets[len(openings)],
                                 target_box=list(box), last_identity_box=list(box), confirmed_at=now, ended=False,
                                 client_type="reachy")


def test_mouth_motion_is_how_much_the_patients_lips_opened_and_closed_lately():
    box = [0.4, 0.3, 0.2, 0.3]
    talking = _session([0.0, 0.3, 0.1, 0.4, 0.05])
    assert attention.mouth_motion(talking, box, 10.0) == pytest.approx(0.4)
    still = _session([0.1] * 10, other=True)                                   # a talking face elsewhere: not theirs
    assert attention.mouth_motion(still, box, 10.0) == pytest.approx(0.0)
    assert attention.mouth_motion(_session([0.1, None, None, 0.2]), box, 10.0) is None   # fewer than 3 faces
    old = _session([0.0, 0.5, 0.0] + [0.1] * 16)                               # their talk is over 1.5 s old
    assert attention.mouth_motion(old, box, 10.0) == pytest.approx(0.0)
    assert attention.mouth_opening(_mouth_points(0.25)) == pytest.approx(0.25)
    assert attention.mouth_opening([[0.5, 0.5]]) is None


def test_look_at_measures_the_mouth_unless_the_check_is_off(monkeypatch):
    session = _session([0.0, 0.3, 0.1, 0.4], now=50.0)
    registry = types.SimpleNamespace(sessions={"s1": session}, by_user={7: "s1"})
    monkeypatch.setattr(monitor_service, "registry", registry)
    monkeypatch.setattr(config, "LIVE_MOUTH_GATE", "shadow")
    look = attention.look_at(7, 50.2)
    assert look.patient and look.mouth == pytest.approx(0.4)
    monkeypatch.setattr(config, "LIVE_MOUTH_GATE", "off")
    assert attention.look_at(7, 50.2).mouth is None


def test_a_name_counts_only_while_recent_and_a_sound_alike_can_be_left_out():
    gate = AttentionGate(0.0)
    gate.heard_name(100.0)
    assert gate.decide(100.0 + attention.NAME_RECENT_SECONDS + 0.1, SIDEWAYS) == (SIDE, "others")
    gate = AttentionGate(0.0)
    gate.heard_name(100.0)
    assert gate.decide(100.5, SIDEWAYS, name=False) == (SIDE, "others")


def test_the_gate_counts_its_decisions_and_the_seconds_of_side_talk():
    gate = AttentionGate(100.0)                                   # side talk until the first decision
    gate.decide(110.0, FACING)
    gate.decide(120.0, TURNED)
    gate.backfills, gate.suppressed, gate.false_names = 1, 2, 3
    summary = gate.summary(125.0)
    assert summary == {"decisions": {"look": 1, "averted": 1}, "side_seconds": 15.0, "backfills": 1,
                       "suppressed": 2, "false_names": 3}
    assert gate.side_for(125.0) == 5.0


@pytest.mark.parametrize("text", ["小慈你好。", "喂，小慈，你看这个。", "日西跳舞给我看。", "日息跳舞给我看。", "日希，你好",
                                  "Hey, Rci, what time is it?", "Ricie, hello.", "Reachy, stop", "曉慈今天好嗎"])
def test_the_names_as_sensevoice_writes_them(text):
    assert attention.has_name(text)


@pytest.mark.parametrize("text", ["小词典在哪里？", "这个要消辞。", "日系的料理很好吃。", "日期是什么时候？", "今天是几月几日",
                                  "I can't reach the shelf.", "", None])
def test_sound_alikes_are_no_name(text):
    assert not attention.has_name(text)
    assert attention.confirm_name(text, "小慈") is None


# The user's 10 real calls of 小慈 as SenseVoice wrote them (17 Nov 2026, Telegram voice messages; the strict list took
# none of them), then the calibration's other positives: its streamed transcripts of the same calls, synthetic calls
# in other tones, a greeting before the name, Traditional, the bye boundary
REAL_CALLS = ["小次。", "小池。", "小吃。", "小车。", "Xzi。", "小ia池。", "小次，你知道谁在讲话吗？", "小次，你听到我的声音吗？"]
OTHER_CALLS = ["Xiao次i。", "Xiao池i。", "小刺，你知道谁在讲话吗？", "喂，小池，你看这个。", "小辞。", "小辭，你在嗎", "小词拜拜。",
               "小疵，你在吗？", "小遲，你在嗎？", "嗯，小吃，你好。", "小次你听到我的声音吗",
               "小四。", "小四，你在嗎？", "小四小四。"]


@pytest.mark.parametrize("text", REAL_CALLS + OTHER_CALLS)
def test_a_call_that_sounds_like_xiaoci_confirms_only_after_the_spotter_heard_xiaoci(text):
    form, how = attention.confirm_name(text, "小慈")
    assert how == "sound" and form[0] in "小Xx"
    assert not attention.has_name(text)                           # a name the spotter missed: the strict list
    assert attention.confirm_name(text, "Reachy") is None         # nor when the spotter heard another name
    assert attention.confirm_name(text, None) is None


# The calibration's negatives (17 Nov 2026): a confusable 小X word that goes on (典, 店, 塘, 停, 郎, 猬, 铁, 货...), the zi /
# si / shi and zi spellings other than the user-added 小四, other 小X names, the word inside a sentence; then the
# real calls no safe rule can take (missed by design), and 小辞碗 (小瓷碗 as SenseVoice wrote it)
NOT_CALLS = ["小吃很好吃。", "小吃店今天没开。", "小池塘结冰了。", "小车停在门口。", "小次郎，你在干什么？", "小词典在哪里？",
             "小辞典借我一下。", "這本小辭典", "小时候我住在台南。", "小子，你给我站住！", "臭小子，又跑去哪里了？", "小四方桌在这里。",
             "小琪，你在哪里？", "小刺猬很可爱。", "小磁铁吸在冰箱上。", "我们去夜市吃小吃。", "小吃货，又饿了？",
             "晓得了，晓得了。", "小姐，请问你要点什么？", "Xavier is here.", "小辞碗破了。",
             "九次。", "脚刺。", "小气。", "表次。", "Xiao城。", "小时。", "小树，你听到我的声音吗？", "小子，你会听到我的声音吗？",
             "小四郎，你好。", "小四輪車。", "我們去找小四。"]


@pytest.mark.parametrize("text", NOT_CALLS)
def test_what_only_starts_like_xiaoci_never_confirms(text):
    assert attention.confirm_name(text, "小慈") is None


@pytest.mark.parametrize("text", ["小吃，夜市才有。", "小池，那里不能游泳。", "小车？大车比较安全。", "小迟，你又迟到了。",
                                  "小词，你查一下。", "小词"])
def test_the_measured_ambiguity_a_xiaochi_said_as_a_call_is_accepted(text):
    """Her cí is heard as chī / chí / chē, so 小吃 / 小池 / 小车 said as a call confirm too: accepted by the user on 17 Nov
    2026, since the four-tone spotter must fire on the utterance first (it never did in 100 such synthetic clips). A
    bare 小词 is cí too: 「小词，你查一下」 was the rule's only false accept in 1056 engineered clips."""
    assert attention.confirm_name(text, "小慈")[1] == "sound"


def test_a_strict_name_confirms_whatever_word_the_spotter_heard():
    assert attention.confirm_name("小慈，你在吗", "小慈") == ("小慈", "list")
    assert attention.confirm_name("我叫Reachy来", "Reachy") == ("Reachy", "list")      # the strict list: anywhere
    assert attention.confirm_name("日西跳舞给我看", None) == ("日西", "list")


def test_the_sound_rule_is_the_calibrations_pattern_its_call_said_once_or_more():
    """The pattern verified against the measured transcripts (17 Nov 2026), its call allowed to come again after
    punctuation or none (review of 17 Nov 2026); on all 3129 texts the calibration measured (its test vectors, its 264
    sentences and every transcript of its audio) it decides as the single call did."""
    punct = "[，,。.！!？?、；;：:…~～\\s]"
    call = ("(?:[小晓曉筱]|x(?:iao|iau|yao)?)[a-z]{0,3}(?:[疵呲跐慈辞辭词詞磁瓷茨雌祠糍餈鹚鷀鶿此泚玼次刺赐賜佽莿吃喫痴癡嗤蚩笞鸱鴟眵"
            "媸螭魑哧池迟遲持驰馳匙弛墀踟篪坻茌尺齿齒耻恥侈豉褫赤斥翅炽熾叱饬飭敕勅啻车車砗硨扯彻徹撤澈掣坼四]|(?:ts|tz|c|z)(?:ih|i|u|y)?|"
            "ch(?:ih|i|y)?|ch(?:e|eh))[a-z]{0,2}")
    user = "小池|小紫"   # the user's own spellings, added 7 Dec 2026 as a second way after the calibrated one
    assert attention.SOUND_CALL.pattern == (
        f"^{punct}*(?:(?:喂|嘿|嗨|欸|诶|誒|哎呀|哎|唉|啊|呀|嗯|喔|哦|噢|呃|哈啰|哈囉|哈喽|哈嘍|你好|hello|hi|hey){punct}*)*"
        f"(?:({call}(?:{punct}*{call})*)(?=[，,。.！!？?、；;：:…~～\\s你妳您拜掰]|$)"
        f"|((?:{user})(?:{punct}*(?:{user}))*)(?!{punct}*(?:{user})|[塘子色]))")
    assert attention.SOUND_CALL.flags & re.IGNORECASE


@pytest.mark.parametrize("text, found", [
    ("小池跳舞给我看", "小池"), ("小紫跳舞给我看", "小紫"), ("小紫，你的作业写完了吗？", "小紫"), ("喂，小紫", "小紫"),
    ("小池小池你在吗", "小池小池"), ("小紫小紫", "小紫小紫"), ("小池你可以跳舞吗", "小池"), ("小池。", "小池"), ("小紫跳舞給我看", "小紫")])
def test_the_users_own_spellings_are_a_call_whatever_follows(text, found):
    """7 Dec 2026, the user: "小紫, 小池 add alternate words". With people around, SenseVoice wrote her 小慈 as 小紫 and as
    小池 said in one breath with a request; both were taken back as sound-alikes and 小慈 stayed quiet."""
    assert attention.sound_call(text) == found
    assert attention.confirm_name(text, "小慈") == (found, "sound")
    assert attention.confirm_name(text, "Reachy") is None and attention.confirm_name(text, None) is None
    assert attention.gpt_live_call(text, "小慈") == (found, "sound")


@pytest.mark.parametrize("text", ["小池塘结冰了。", "小池子里有鱼", "小紫色的花很漂亮", "小池小池塘", "小紫小紫色", "我们去小池那边"])
def test_a_word_the_users_spellings_begin_is_no_call(text):
    assert attention.confirm_name(text, "小慈") is None


@pytest.mark.parametrize("text, found", [("小次小次", "小次小次"), ("小次，小次", "小次，小次"), ("喂，小池小池。", "小池小池"),
                                         ("小次小次你在吗", "小次小次"), ("小慈，小次", "小慈，小次")])
def test_a_call_said_twice_is_a_call(text, found):
    """Review of 17 Nov 2026: 「小慈小慈」 said quickly after no answer, written 小次小次, was taken back as a sound-alike
    (the boundary after the first 小次 was 小)."""
    assert attention.sound_call(text) == found
    assert attention.confirm_name(text, "小慈") is not None


@pytest.mark.parametrize("text", ["小吃小吃店", "小次小次郎", "小池小池塘", "小车车"])
def test_a_call_said_twice_still_needs_the_boundary_after_it(text):
    assert attention.confirm_name(text, "小慈") is None


@pytest.mark.parametrize("text, word, found", [
    ("小慈你會聽到我的聲音嗎", "小慈", ("小慈", "list")), ("曉慈你好", "小慈", ("晓慈", "list")),
    ("瑞奇，幫我看一下", "Reachy", ("瑞奇", "list")), ("Reachy, hello", "Reachy", ("Reachy", "list")),
    ("你好，瑞奇？", "Reachy", ("瑞奇", "list")),
    ("小刺，你在嗎", "小慈", ("小刺", "sound")), ("你好，小辭？", "小慈", ("小辞", "sound")), ("  小辞，", "小慈", ("小辞", "sound")),
    ("小次你會聽到我的聲音嗎", "小慈", ("小次", "sound"))])
def test_gpt_lives_transcript_names_xiaoci_in_call_position(text, word, found):
    assert attention.gpt_live_call(text, word) == found


@pytest.mark.parametrize("text, word", [("我在看小慈的照片", "小慈"), ("我想買小刺蝟", "小慈"), ("小辭典在哪裡？", "小慈"),
                                        ("你會聽到我的聲音嗎", "小慈"), ("小刺，你在嗎", "Reachy"), ("", "小慈"), (None, "小慈")])
def test_a_name_inside_a_sentence_or_none_is_no_call_for_gpt_live(text, word):
    assert attention.gpt_live_call(text, word) is None


@pytest.mark.parametrize("text, candidate", [("小次你会听到我的声音吗", "小次"), ("小子，你在吗", "小子"),
                                             ("嗯，小次？", "小次"), ("Richi, hello", None), ("哦", None), ("", None)])
def test_the_logged_candidate_is_the_two_characters_in_call_position_only(text, candidate):
    assert attention.call_candidate(text) == candidate


def test_the_ring_keeps_the_last_seconds_and_gives_the_frames_since_a_time():
    ring = AudioRing(seconds=2.0)
    for step in range(30):
        ring.add(100.0 + step * 0.25, bytes([step]))
    assert ring.since(106.0) == [bytes([step]) for step in range(24, 30)]
    assert len(ring.since(0.0)) == 9                               # 2 s back from the newest, both ends kept
    ring.clear()
    assert ring.since(0.0) == []
