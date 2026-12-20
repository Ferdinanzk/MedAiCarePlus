"""Who the memory notes are about (services/memory_people.py): the people and topics of the web page's picture."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
import types

_asyncpg_stub = types.ModuleType("asyncpg")
_asyncpg_stub.Pool = object
sys.modules.setdefault("asyncpg", _asyncpg_stub)

import pytest

from app.services import memory, memory_people


def notes(*rows):
    """(kind, subject, text), the newest first."""
    now = datetime(2026, 12, 19, 10, tzinfo=timezone.utc)
    return [{"kind": kind, "subject": memory.normalise_subject(subject or text), "text": text,
             "created_at": now - timedelta(days=index)} for index, (kind, subject, text) in enumerate(rows)]


def people(*rows):
    return {(group["relation"], group["name"]): [subject for _, subject in group["notes"]]
            for group in memory_people.groups(notes(*rows)) if group["kind"] == "person"}


def test_several_notes_about_one_person_are_one_person():
    assert people(("person", "女兒淑芬", "女兒淑芬住在台中，在國小當老師"),
                  ("person", "daughter", "女兒淑芬週末會回來吃飯"),
                  ("person", "daughter_phone", "女兒每天晚上打電話回來")) == {
        ("女兒", "淑芬"): ["女兒淑芬", "daughter", "daughter_phone"]}


def test_two_people_with_the_same_relation_stay_two():
    found = people(("person", "孫子小明", "孫子小明在新竹上班"), ("person", "孫子家豪", "孫子家豪還在讀書"),
                   ("person", "grandson", "孫子最近在準備考試"))
    # the last note does not say which grandson: it goes to neither
    assert found == {("孫子", "小明"): ["孫子小明"], ("孫子", "家豪"): ["孫子家豪"], ("孫子", ""): ["grandson"]}


@pytest.mark.parametrize("subject, text, relation, name", [
    # the shapes of the real notes (19 Dec 2026)
    ("li_ming", "志明是我孫子", "孫子", "志明"),
    ("志明_孫子", "志明是我的孫子", "孫子", "志明"),
    ("志明_孫子", "李志明 您孫子", "孫子", "李志明"),
    ("志明_孫子", "李志明 親孫子", "孫子", "李志明"),
    ("志明_孫子", "李志明 大孫子", "大孫子", "李志明"),
    ("志明_孫子", "李志明是小孫子", "小孫子", "李志明"),
    ("鄰居陳太太", "鄰居陳太太每天早上來找我散步", "鄰居", "陳太太"),
    ("兒子志豪", "兒子志豪在越南工作", "兒子", "志豪"),
    ("grandson", "孫子每個月回來一次", "孫子", ""),
    # typed on the web page: the subject is the whole sentence and says nothing more
    ("", "女兒住台中", "女兒", ""),
    ("", "孫子小明喜歡打籃球", "孫子", "小明"),
    ("", "朋友阿輝以前跟我同事", "朋友", "阿輝"),
    ("", "孫女 Amy 在美國讀書", "孫女", "Amy"),
    ("", "孫女名叫美惠，很孝順", "孫女", "美惠"),
    ("amy", "Amy 是孫女", "孫女", "Amy"),
    ("", "淑芬住在台中", "", ""),
    # whole words, not the piece the relation list finds
    ("", "我媽以前在市場賣菜", "媽媽", ""),
    ("", "妹妹住在嘉義", "妹妹", ""),
    ("", "大女兒在高雄，小女兒在台北", "大女兒", ""),
    ("", "外甥女下個月結婚", "外甥女", ""),
    ("", "岳母九十歲了", "岳母", ""),
    ("", "老婆以前是護士", "太太", ""),
    # no names
    ("", "孫子小時候住在我家", "孫子", ""),
    ("", "孫子小學三年級", "孫子", ""),
    ("", "最疼的是孫女", "孫女", ""),
    ("", "今天 我孫子來看我", "孫子", ""),
    ("", "週末 我孫子來看我", "孫子", ""),
    ("孫子考試", "孫子考試考完了", "孫子", ""),
    ("", "女兒的朋友阿珠很會唱歌", "女兒", ""),
    # English
    ("", "My daughter Elizabeth lives in Taichung", "daughter", "Elizabeth"),
    ("", "Christopher is my grandson", "grandson", "Christopher"),
    ("", "Daughter-in-law Penelope works at a bank", "daughter-in-law", "Penelope"),
    ("", "Daughter lives in Taichung", "daughter", ""),
    ("", "He is my friend", "friend", ""),
    ("", "Two sons in Tainan", "son", ""),
])
def test_relation_and_name_of_a_note(subject, text, relation, name):
    assert list(people(("person", subject, text))) == [(relation, name)]


def test_a_full_name_and_the_given_name_are_the_same_person():
    found = people(("person", "", "李志明 您孫子"), ("person", "zhi_ming", "志明是我孫子"))
    assert list(found) == [("孫子", "李志明")]
    assert list(people(("person", "", "朋友小明愛唱歌"), ("person", "", "孫子小明在新竹"))) == [("朋友", "小明"), ("孫子", "小明")]


def test_the_eldest_and_the_youngest_are_two_and_a_plain_grandson_is_neither():
    """Invented notes in the shape that gave five bubbles: until now five, all called 孫子."""
    found = people(("person", "志明_孫子", "李志明 大孫子"), ("person", "家豪_孫子", "家豪 小孫子"), ("person", "zhi_ming", "志明是我孫子"),
                   ("person", "jia_hao", "家豪是孫子"), ("person", "grandson", "孫子最近在準備考試"),
                   ("person", "eldest", "大孫子下個月要當兵"))
    assert found == {("大孫子", "李志明"): ["志明_孫子", "zhi_ming", "eldest"], ("小孫子", "家豪"): ["家豪_孫子", "jia_hao"],
                     ("孫子", ""): ["grandson"]}


def test_a_note_belongs_to_everybody_it_names():
    found = people(("person", "女兒淑芬", "女兒淑芬週末會帶孫女美惠回來"), ("person", "孫女美惠", "孫女美惠讀護理系"),
                   ("event", "visit", "美惠週日要來看我"), ("like", "cooking", "會煮滷肉飯，孫女最愛吃"),
                   ("like", "tea", "喜歡喝烏龍茶"))
    assert found == {("女兒", "淑芬"): ["女兒淑芬"], ("孫女", "美惠"): ["女兒淑芬", "孫女美惠", "visit", "cooking"]}


@pytest.mark.parametrize("text", [
    "初一十五去媽祖廟拜拜", "母親節要去吃飯", "喜歡跟朋友去爬山", "女兒的朋友開了一間店", "以前在國小當老師", "陳太太送我一盆花",
])
def test_a_word_that_is_not_this_person_names_nobody(text):
    found = people(("person", "", "媽媽以前很會做菜"), ("person", "", "朋友阿輝愛唱歌"), ("person", "", "朋友阿珠愛跳舞"),
                   ("person", "", "老師教過我書法"), ("person", "", "太太很會做菜"), ("like", "x", text))
    assert not [key for key, subjects in found.items() if "x" in subjects]


def test_topics_hold_every_other_note_and_the_call_name_is_no_topic():
    found = memory_people.groups(notes(("name", "preferred_name", "林奶奶"), ("event", "trip", "下週去日月潭玩"),
                                       ("like", "tea", "喜歡喝茶"), ("routine", "nap", "每天睡午覺"), ("like", "opera", "喜歡歌仔戲")))
    assert [(group["kind"], group["notes"]) for group in found] == [
        ("like", [("like", "tea"), ("like", "opera")]), ("routine", [("routine", "nap")]), ("event", [("event", "trip")])]


def test_no_note_is_left_out_however_many_there_are():
    rows = [("person", f"p{i}", f"朋友阿{chr(0x4e00 + i)}愛唱歌{i}") for i in range(30)]
    rows += [("like", f"l{i}", f"喜歡散步{i}") for i in range(30)]
    found = memory_people.groups(notes(*rows))
    assert {note for group in found for note in group["notes"]} == {(kind, subject) for kind, subject, _ in rows}


def test_who_a_note_is_about_has_one_owner():
    """memory decides what is a relative's note, memory_graph and tool_intents search with the same words, memory_people
    says who. Nobody else reads the relation words, and the web page gets the people ready made."""
    root = Path(memory_people.__file__).resolve().parents[2]
    readers = {path.name for path in (root / "app").rglob("*.py") if "memory._RELATION" in path.read_text("utf-8")}
    assert readers == {"memory_graph.py", "memory_people.py", "tool_intents.py"}
    for path in (root / "frontend_source" / "src").rglob("*.ts*"):
        assert "外甥" not in path.read_text("utf-8"), f"{path.name}: relations are told apart in services/memory_people.py"
