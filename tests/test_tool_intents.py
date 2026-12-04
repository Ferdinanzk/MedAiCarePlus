import pytest
import sys
import types

_asyncpg_stub = types.ModuleType("asyncpg")
_asyncpg_stub.Pool = object
sys.modules.setdefault("asyncpg", _asyncpg_stub)

from app.services import tool_intents


@pytest.mark.parametrize("words", ["好好小慈我現在要吃藥", "小慈，我現在想吃藥", "我要吃藥了",
                                   "請陪我吃藥", "I want to take my medicine", "I'm ready to take my pills"])
def test_current_medicine_requests_start_intake_instead_of_claiming_it_finished(words):
    assert tool_intents.detect(words) == "take_medicine"
    assert not tool_intents.claims_intake(words)


@pytest.mark.parametrize("words", ["我不要吃藥", "我想吃藥，等一下再說", "明天提醒我吃藥", "我想吃蘋果",
                                   "我媽媽想吃藥", "我想知道吃什麼藥", "what medicine should I take",
                                   "I want to take my medicine later", "我想吃藥，不對，我不要吃",
                                   "如果我想吃藥，你會怎樣", "他說我想吃藥", "昨天我想吃藥",
                                   "If I want to take my medicine", "She said I want to take my medicine"])
def test_questions_future_food_other_people_and_retractions_do_not_start_medicine(words):
    assert tool_intents.detect(words) != "take_medicine"


def test_named_medicine_request_matches_only_the_patients_known_medicine():
    names = {"Acetal 500mg", "二甲雙胍"}
    assert tool_intents.detect("好好，小慈，我想吃 Acetal 現在", medicine_names=names) == "take_medicine"
    assert tool_intents.requested_medication("我想吃 Acetal 現在", names) == "Acetal 500mg"
    assert tool_intents.detect("我想吃二甲雙胍", medicine_names=names) == "take_medicine"
    assert tool_intents.detect("我想吃香蕉", medicine_names=names) is None


@pytest.mark.parametrize("words", [
    "我女兒是做什麼工作的",
    "喜歡聽誰的歌",
    "有誰來找我",
    "我孩子最近忙什麼",
    "你記得我早上做什麼嗎",
])
def test_memory_questions_are_delegated(words):
    assert tool_intents.detect(words) == "memory"


@pytest.mark.parametrize("words, expected", [
    ("我女兒在高雄當老師", None),
    ("今天天氣很好", None),
    ("跳舞給我看", "dance"),
])
def test_memory_backstop_does_not_fire_for_statements_weather_or_dance(words, expected):
    assert tool_intents.detect(words) == expected


def test_memory_request_is_still_identified_for_transcript_backstop():
    assert tool_intents.detect("我早上都做什麼") == "memory"


@pytest.mark.parametrize("reply", ["不知道", "不記得", "沒聽您說過", "不太確定", "不清楚", "我好像沒", "I don't know", "I don't remember", "not sure"])
def test_memory_reply_uncertainty_phrases(reply):
    assert tool_intents.memory_uncertain_reply(reply)


@pytest.mark.parametrize("reply", ["您女兒在高雄當老師", "今天天氣很好", "I remember your daughter"])
def test_a_confident_memory_reply_is_not_uncertain(reply):
    assert not tool_intents.memory_uncertain_reply(reply)


MEDICINES = ("Acetal 500mg", "Metformin 二甲雙胍（Glucophage）", "Amlodipine 氨氯地平（Norvasc）")


@pytest.mark.parametrize("alias,index", [
    ("Acetal 500mg", 0), ("Acetal", 0), ("ACETAL", 0),
    ("Metformin", 1), ("二甲雙胍", 1), ("二甲双胍", 1), ("glucophage", 1),
    ("Amlodipine", 2), ("氨氯地平", 2), ("Norvasc", 2),
    (MEDICINES[1], 1), (MEDICINES[2], 2),
])
@pytest.mark.parametrize("form", ["我要吃{}", "我選擇要 吃{}", "我決定要吃{}", "我要來吃{}", "我想現在吃{}", "小慈我要吃{}的藥"])
def test_exact_medicine_aliases_and_natural_wants(alias, index, form):
    words = form.format(alias)
    assert tool_intents.requested_medication(words, MEDICINES) == MEDICINES[index]
    assert tool_intents.medication_request(words, MEDICINES)


@pytest.mark.parametrize("words", ["我要吃飯", "我要吃安利地亭", "我要吃 Acetaline", "我要吃 xAcetal",
                                   "我要吃 Acetal123", "我要吃 mg", "我要吃500", "我要吃氨氯地平嗎",
                                   "我要吃氨氯地平？", "我不想現在吃 Acetal", "提醒我我要吃氨氯地平",
                                   "我要吃 Acetal 和 Metformin 的藥", "我選擇要吃二甲雙胍，等一下"])
def test_medicine_aliases_do_not_weaken_request_safety(words):
    assert not tool_intents.medication_request(words, MEDICINES)


@pytest.mark.parametrize("words", ["我想吃藥好不好", "我想吃藥但不是現在", "I want to take Acetal, should I",
                                   "I want to take Acetal, is it okay"])
def test_unpunctuated_questions_or_postponements_are_not_start_requests(words):
    assert not tool_intents.medication_request(words, MEDICINES)


def test_specific_names_brand_parentheses_and_ambiguity():
    assert tool_intents.requested_medication("Acetal 500mg", ["Acetal", "Acetal 500mg"]) == "Acetal 500mg"
    assert tool_intents.requested_medication("Acetal 和 二甲双胍", MEDICINES) is None
    assert tool_intents.requested_medication("Norvasc", ["Amlodipine (Norvasc)"]) == "Amlodipine (Norvasc)"
    assert tool_intents.requested_medication("alpha beta", ["Alpha Beta 20mg"]) == "Alpha Beta 20mg"
    assert tool_intents.requested_medication("共享藥", ["共享藥 5mg", "共享藥 10mg"]) is None


@pytest.mark.parametrize("words", ["好", "好啊", "好的", "要", "對", "可以", "嗯好", "OK", "yes", "小慈，好啊", "好，我要", "我要", "小慈，我要"])
def test_only_short_affirmatives_accept_a_medicine_offer(words):
    assert tool_intents.medication_affirmative(words)


@pytest.mark.parametrize("words", ["不要", "等一下", "好嗎?", "好？", "好，明天", "我要吃飯", "好，我不吃", "yes but later"])
def test_negative_questions_and_qualified_yes_are_not_acceptance(words):
    assert not tool_intents.medication_affirmative(words)


@pytest.mark.parametrize("offer,expected", [
    ("現在是 Acetal 喔，不是氨氯地平。要再看看嗎？", MEDICINES[0]),
    ("Acetal，要吃嗎？", MEDICINES[0]), ("我們來吃藥好嗎", MEDICINES[0]),
    ("要吃嗎？", MEDICINES[0]), ("要現在吃嗎？", MEDICINES[0]),
    ("要現在吃藥嗎？", MEDICINES[0]), ("Want to take Acetal?", MEDICINES[0]),
    ("氨氯地平，要吃嗎？", None), ("Acetal 是您的藥。", None), ("要跳舞嗎？", None),
    ("要吃 Acetal 還是 Metformin？", None),
    ("不要吃 Acetal 好嗎？", None), ("Acetal 吃完了嗎？", None), ("Acetal 是什麼？", None),
    ("Don't take Acetal, okay?", None), ("要吃飯嗎？", None),
])
def test_offers_must_resolve_to_one_pending_allowed_medicine(offer, expected):
    doses = [{"med_name": name, "status": "pending_allowed" if i == 0 else "refused_not_due"}
             for i, name in enumerate(MEDICINES)]
    assert tool_intents.offered_medication(offer, doses, MEDICINES) == expected
