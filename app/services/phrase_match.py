"""English phrase compilation shared by the mood and risk keyword detectors."""

import re


def compile_english_phrase(word: str) -> re.Pattern:
    """Keep ASCII letter boundaries and allow spaces or hyphens between phrase parts."""
    # Not \b: Chinese characters count as word characters; adjacent English must still match.
    words = [re.escape(part) for part in re.split(r"[\s\-]+", word.replace("'", ""))]
    return re.compile(r"(?<![a-z])" + r"[\s\-]*".join(words) + r"(?![a-z])")
