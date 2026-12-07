"""Pin every mood/risk English pattern and guard its compiler's ownership."""

from pathlib import Path
import re

import pytest

from app.services import affect, conversation
from app.services.phrase_match import compile_english_phrase


ROOT = Path(__file__).resolve().parents[1]
ENGLISH_LISTS = [
    (f"affect.{kind}", words, affect._LATIN, affect._english, affect._ENGLISH[kind])
    for kind, words in affect.WORDS.items()
] + [
    ("affect.reply", affect.REPLY_SAD, affect._LATIN, affect._english, affect._REPLY_ENGLISH),
] + [
    (f"risk.{kind}", words, conversation._LATIN, conversation._english_pattern, conversation._ENGLISH[kind])
    for kind, words in conversation.RISK_WORDS.items()
]


@pytest.mark.parametrize("name,entries,latin,compiler,patterns", ENGLISH_LISTS,
                         ids=[case[0] for case in ENGLISH_LISTS])
def test_every_english_entry_keeps_its_pattern_and_flags(name, entries, latin, compiler, patterns):
    english = [word for word in entries if latin.search(word)]
    assert english, name
    assert len(patterns) == len(english)
    for word, stored in zip(english, patterns):
        # The original compiler, deliberately independent of the new owner.
        words = [re.escape(part) for part in re.split(r"[\s\-]+", word.replace("'", ""))]
        old = re.compile(r"(?<![a-z])" + r"[\s\-]*".join(words) + r"(?![a-z])")
        for actual in (compile_english_phrase(word), compiler(word), stored):
            assert actual.pattern == old.pattern, (name, word)
            assert actual.flags == old.flags, (name, word)


def test_english_phrase_boundary_has_one_owner():
    owner = ROOT / "app/services/phrase_match.py"
    duplicates = []
    for path in sorted((ROOT / "app").rglob("*.py")):
        if path == owner:
            continue
        source = path.read_text(encoding="utf-8-sig")
        if r"(?<![a-z])" in source and r"[\s\-]*" in source:
            duplicates.append(str(path.relative_to(ROOT)))
    assert not duplicates, "Use phrase_match.compile_english_phrase instead: " + ", ".join(duplicates)
