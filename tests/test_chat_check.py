"""app/ops/chat_check.py: grading a stored live chat for speed, silenced answers and accuracy (no database: the rows
are built here in the shape conversation and conversation_turn store them)."""

import sys
import types
from datetime import datetime, timedelta, timezone

_asyncpg_stub = types.ModuleType("asyncpg")
_asyncpg_stub.Pool = object
sys.modules.setdefault("asyncpg", _asyncpg_stub)

from app.ops import chat_check  # noqa: E402

T0 = datetime(2026, 11, 17, 13, 55, tzinfo=timezone.utc)


def _chat(live=None):
    return {"conversation_id": "aeae6a52-0000-0000-0000-000000000000", "started_at": T0,
            "ended_at": T0 + timedelta(minutes=9), "end_reason": "ended_on_web", "live": live or {"stretches": 2}}


def _turns(*rows):
    """(role, text, metrics) rows, 5 s apart, numbered from 1."""
    return [{"turn_id": i, "role": role, "text": text, "created_at": T0 + timedelta(seconds=5 * i), "metrics": metrics}
            for i, (role, text, metrics) in enumerate(rows, start=1)]


def _reply(first_ms, suppressed=False):
    return {"live": {"first_audio_ms": first_ms, "hold_ms": 0 if suppressed else 550, "cut": False,
                     **({"suppressed": True} if suppressed else {})}}


def _patient(decision="engaged"):
    return {"gate": {"decision": decision, "reason": "look"}, "live": {"transcript_ms": 1200}}


def _checks(result, level):
    return [check for lvl, check, *_ in result["findings"] if lvl == level]


def test_a_brisk_chat_where_every_answer_plays_is_ok():
    turns = _turns(("patient", "今天天氣怎麼樣", _patient()), ("reachy", "好，我來看看喔。", _reply(1100)),
                   ("patient", "謝謝你", _patient()), ("reachy", "不客氣。", _reply(900)))
    result = chat_check.grade(_chat(), turns)
    assert result["verdict"] == "OK" and result["findings"] == []
    assert result["fast"] == {"replies": 2, "p50": 1100, "p90": 1100, "max": 1100}


def test_an_answer_dropped_after_the_lead_in_played_fails():
    """Chat aeae6a52's shape: the lead-in played, then the lookup's answer was never played."""
    turns = _turns(("patient", "小慈，幫我看花蓮的天氣", _patient("side")), ("reachy", "好，我來看看喔。", _reply(1300)),
                   ("reachy", "花蓮現在二十三度。", _reply(10804, suppressed=True)))
    result = chat_check.grade(_chat(), turns)
    assert result["verdict"] == "FAIL"
    assert ("FAIL", "silenced") in [(lvl, check) for lvl, check, *_ in result["findings"]]
    dropped = next(ids for lvl, check, _, ids in result["findings"] if lvl == "FAIL" and check == "silenced")
    assert dropped == [3]
    assert "accurate" in _checks(result, "WARN")          # the named request was judged side talk at its onset
    assert result["fast"]["replies"] == 1                  # a reply never played has no first sound to count


def test_an_answer_to_a_named_request_never_played_fails():
    turns = _turns(("patient", "小次，你聽得到嗎", _patient("side")), ("reachy", "聽得到喔。", _reply(1500, suppressed=True)))
    assert chat_check.grade(_chat(), turns)["verdict"] == "FAIL"


def test_a_reply_to_side_talk_kept_off_only_warns():
    turns = _turns(("patient", "媽，晚餐要吃什麼", _patient("side")), ("reachy", "我覺得吃麵不錯。", _reply(1200, suppressed=True)))
    result = chat_check.grade(_chat(), turns)
    assert result["verdict"] == "WARN" and _checks(result, "WARN") == ["silenced"]


def test_a_slow_median_fails_and_a_slow_reply_warns():
    slow = _turns(("patient", "你好", _patient()), ("reachy", "你好。", _reply(2600)),
                  ("patient", "在嗎", _patient()), ("reachy", "在喔。", _reply(3400)))
    result = chat_check.grade(_chat(), slow)
    assert _checks(result, "FAIL") == ["fast"] and _checks(result, "WARN") == ["fast"]
    one_slow = _turns(("patient", "你好", _patient()), ("reachy", "你好。", _reply(900)),
                      ("patient", "在嗎", _patient()), ("reachy", "在喔。", _reply(800)),
                      ("patient", "幾點了", _patient()), ("reachy", "三點。", _reply(3200)))
    result = chat_check.grade(_chat(), one_slow)
    assert result["verdict"] == "WARN" and _checks(result, "WARN") == ["fast"]


def test_a_reply_with_no_patient_turn_before_it_is_not_timed():
    """Chat 048d85f9's shape: the opening, then GPT-Live spoke 8.8 s after a stretch started, nobody's words before it."""
    turns = _turns(("reachy", "今天感覺怎麼樣？", {}), ("reachy", "我在這裡陪你。", _reply(8838)))
    result = chat_check.grade(_chat(), turns)
    assert result["fast"] is None and result["verdict"] == "OK"


def test_the_patient_repeating_dropped_audio_sound_alikes_and_a_fallback_warn():
    turns = _turns(("patient", "小慈小慈，你現在看到什麼", _patient("engaged")), ("reachy", "我看看。", _reply(1100)),
                   ("patient", "小慈小慈，你現在看到什麼", _patient("engaged")))
    live = {"stretches": 3, "audio_send": {"dropped_s": 16.0, "skipped_s": 13.1},
            "attention": {"false_names": 3}, "fallback_reason": "live_unavailable"}
    result = chat_check.grade(_chat(live), turns)
    assert result["verdict"] == "WARN"
    texts = [text for _, _, text, _ in result["findings"]]
    assert any("16.0 s" in text for text in texts) and any("3 name" in text for text in texts)
    assert any("twice" in text for text in texts) and any("live_unavailable" in text for text in texts)


def test_the_report_names_turns_and_times_never_the_words():
    turns = _turns(("patient", "小慈，幫我看花蓮的天氣", _patient("side")), ("reachy", "好，我來看看喔。", _reply(1300)),
                   ("reachy", "花蓮現在二十三度。", _reply(10804, suppressed=True)))
    lines = chat_check.report(_chat(), turns, chat_check.grade(_chat(), turns))
    text = "\n".join(lines)
    assert lines[0].startswith("aeae6a52  11-17 21:55") and "verdict:   FAIL" in text
    assert "turns 3 21:55:15" in text
    assert all(turn["text"] not in text for turn in turns)
