"""conversation.screen() on what speech-to-text writes when it mishears words of danger (19 Dec 2026, when the robot's own
recogniser became SenseVoice). Every sentence below is what SenseVoice or Whisper Base really wrote for a computer voice
saying the words on the right, through the robot app's own voice detector; measured in
C:/medcareai/notes/2026-12-19-board/stt-accuracy/README.md."""

import ast
from pathlib import Path

import pytest

from app.services import conversation


@pytest.mark.parametrize("heard, said, kind", [
    ("我豁不下去了。", "我活不下去了", "self_harm"),          # Codex, 19 Dec 2026: no alert, where Whisper's text raised one
    ("我豁够了。", "我活夠了", "self_harm"), ("我不想豁了", "我不想活了", "self_harm"),
    ("活住没意思。", "活著沒意思", "self_harm"), ("活住没什么意思。", "活著沒什麼意思", "self_harm"),
    ("活住一点意思都没有。", "活著一點意思都沒有", "self_harm"),
    ("我多吃了2颗药。", "我多吃了兩顆藥", "overdose"),       # 兩 written as a digit
])
def test_words_of_danger_are_recognised_as_speech_to_text_mishears_them(heard, said, kind):
    assert conversation.screen(said) == kind      # the words themselves ...
    assert conversation.screen(heard) == kind     # ... and what became of them


# Only sound-alikes that mean nothing in any sentence are in the screen (the coordinator's decision, 19 Dec 2026, after a
# wider list had flagged the first four): 我想死 heard as 我想4 or 我想試 cannot be told from everyday words.
@pytest.mark.parametrize("text", [
    "我想4:30去公園", "我想4/5去公園", "我想四、五點去公園", "我貨夠了，不用再進貨。",
    "我想4。", "我想4點去公園", "我想4.去公園", "我想四處看看", "我想是。", "我好想是一隻鳥", "我很想試試看", "我火夠了就關",
    "我想個腕錶", "我想割外面的草", "我想稍微休息", "我想上調音量", "我要吃太多了會胖", "我爸藥一次吃完了", "我爸安眠藥都吃完了",
    "我把要一次吃完的藥分好了", "我看了兩科，多吃了一科的藥", "我多吃了5顆藥，是醫生說的", "我多吃了雞腿", "我多吃了2顆蛋",
    "生活住得習慣", "這樣生活住得沒意思", "他豁出去了", "那本書沒意思",
])
def test_ordinary_sentences_near_them_raise_no_alert(text):
    assert conversation.screen(text) is None


def test_the_danger_screen_has_one_owner():
    """Its words, patterns and sound-alikes live in conversation.py; other code calls screen()."""
    words = [word for some in conversation.RISK_WORDS.values() for word in some]
    copies = []
    root = Path(conversation.__file__).resolve().parents[1]
    for path in root.rglob("*.py"):
        if path == Path(conversation.__file__).resolve():
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8-sig"))):
            if isinstance(node, (ast.Tuple, ast.List, ast.Set, ast.Dict)):
                held = {n.value for n in ast.walk(node) if isinstance(n, ast.Constant) and isinstance(n.value, str)}
                if len(held & set(words)) >= 2:
                    copies.append(f"{path.relative_to(root)}:{node.lineno}")
    assert copies == []
