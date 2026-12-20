"""Who and what the patient's memory notes are about: the people (relation and name) and topics of the web page's picture.

Each person note has a subject of its own, so five notes about two grandsons are five subjects; here they are two people.
A name is only taken where the note says it beside the relation (孫子小明, 志明是我孫子, 孫女 Amy). With two grandsons, a
note that does not say which one it means stays under 孫子 alone, not under one of the two."""

import re
import unicodedata

from app.services import memory

TOPICS = ("like", "routine", "event")

# The whole word around a piece memory._RELATION finds (媽 in 舅媽, 甥 in 外甥女), longest first. 嶽母: _fold writes 岳 so.
_WHOLE = ("外祖父|外祖母|祖父|祖母|嶽父|嶽母|伯父|伯母|叔公|舅公|姑婆|姨婆|姑媽|姨媽|舅媽|姑丈|姨丈|姊夫|姐夫|妹夫|妹婿|弟媳|弟妹"
          "|父母|爸媽|父親|母親|爸爸|媽媽|兄弟姊妹|弟兄姊妹|兄弟|姊妹|姐妹|哥哥|姊姊|姐姐|弟弟|妹妹|嫂嫂|叔叔|伯伯|舅舅|姑姑|阿姨|嬸嬸"
          "|外甥女|外甥|姪子|姪女|外孫女|外孫|孫女婿|孫媳婦|媳婦|妻子|男朋友|女朋友|牌友|舞友|球友|網友|女兒|兒子|孫子|孫女"
          "|[哥姊姐弟妹嫂舅叔伯姨姑]")
_KIN = re.compile(rf"阿[爸母公嬤伯姨嬸姑舅兄姊姐弟妹嫂]|[大二三四五小么乾表堂]?(?:{_WHOLE})"
                  r"|\b(?:daughter|son|mother|father|sister|brother)s?-in-law\b|" + memory._RELATION.pattern)
# No relative, though a relation word is in it.
_NOT_KIN = re.compile("媽祖|[父母]親節|神父|師父|小姐")
_SAME = {"爸": "爸爸", "父": "爸爸", "父親": "爸爸", "阿爸": "爸爸", "媽": "媽媽", "母": "媽媽", "母親": "媽媽", "阿母": "媽媽",
         "哥": "哥哥", "兄": "哥哥", "阿兄": "哥哥", "姊": "姊姊", "姐": "姊姊", "姐姐": "姊姊", "阿姊": "姊姊", "阿姐": "姊姊",
         "弟": "弟弟", "阿弟": "弟弟", "妹": "妹妹", "阿妹": "妹妹", "嫂": "嫂嫂", "阿嫂": "嫂嫂", "叔": "叔叔", "伯": "伯伯",
         "阿伯": "伯伯", "舅": "舅舅", "阿舅": "舅舅", "姑": "姑姑", "阿姑": "姑姑", "姨": "阿姨", "嬸": "嬸嬸", "阿嬸": "嬸嬸",
         "姪": "姪子", "甥": "外甥", "孫仔": "孫子", "妻": "太太", "妻子": "太太", "老婆": "太太", "丈夫": "先生", "老公": "先生",
         "嶽父": "岳父", "嶽母": "岳母", "友": "朋友", "好友": "朋友", "隔壁": "鄰居", "厝邊": "鄰居", "小孩": "孩子",
         "mom": "mother", "mum": "mother", "dad": "father", "neighbor": "neighbour", "kid": "child"}
# People have several of these: a note without a name never joins the one that has a name.
_MANY = re.compile("友|鄰居|同學|同事|老師|學生|親戚|親家|家人|孩子|子女|兒女|孫輩|friend|neighbour|classmate|colleague"
                   "|coworker|cousin|relative|family|child|sibling|parent")
# Before a relation word that is the patient's own: the start, a pause, 我, or what one does with somebody.
_OWN = re.compile(r"(?:^|[\s,，、。；;：:！!]|[我您](?:的)?|[跟和與及陪帶幫給找讓叫請想念看接教])$")

_CJK = "\u4e00-\u9fff"
_LATIN_NAME = r"[A-Z][A-Za-z'’-]+"
_NAME_AFTER = re.compile(
    rf"\s*(?:名字)?(?:(?:名?叫(?:做|作)?|named|called)\s*(?:(?P<told>[{_CJK}]{{2,3}})(?=[\s,，、。；;]|$))?)?\s*"
    rf"(?P<name>{_LATIN_NAME}|阿[{_CJK}]|小(?![時學孩朋聲心姐妹弟睡吃狗貓店說氣便型兩三的])[{_CJK}]"
    rf"|[{_CJK}](?:太太|先生|小姐|媽媽|伯伯|阿姨|老師|奶奶|爺爺))?")
_NAME_BEFORE = re.compile(rf"([{_CJK}]{{2,3}})(?:\s*是\s*[我您你]?的?|\s+[{_CJK}]?的?)|({_LATIN_NAME})\s*是\s*[我您你]?的?"
                          rf"|({_LATIN_NAME})(?:,| is)(?: \w+){{0,2}} ")
_NOT_A_NAME = re.compile("[的最在去說住有了不很是和跟老們我您你他她這那]|[今明昨]天|以前|現在|最近|[上下每]週|週[末一二三四五六日]|每天|早上|晚上|平常|大家"
                         "|考試|結婚|生日|工作|上班|上學|讀書|搬家|回來|回家|出國|旅行|吃飯|電話"
                         "|^(?:He|She|It|They|This|That|My|The|His|Her|Who|And)$")


def _forms(text: str) -> tuple[str, str]:
    """The note as written and in the form relation words are matched in (_fold), letter for letter."""
    raw, folded = unicodedata.normalize("NFKC", text), memory._fold(text)
    folded = _NOT_KIN.sub(lambda found: "○" * len(found.group()), folded)
    return (raw if len(raw) == len(folded) else folded), folded


def _relation(word: str) -> str:
    """The relation as shown. 大女兒 stays 大女兒; 媽, 老婆 and neighbors become 媽媽, 太太 and neighbour."""
    if word.isascii() and not word.endswith("in-law"):
        word = word.removesuffix("s")
    return _SAME.get(word, word)


def _base(relation: str) -> str:
    """大女兒 and 女兒 are both a daughter."""
    return _relation(relation[1:]) if len(relation) > 1 and relation[0] in "大二三四五小么" else relation


def _name_beside(raw: str, folded: str, kin: re.Match, subject: str) -> str:
    rest = folded[kin.end():]
    skipped = len(rest) - len(rest.lstrip())
    if subject != memory.normalise_subject(raw):   # else it is the sentence itself, typed on the web page
        for part in _KIN.sub("_", subject).split("_"):
            if re.fullmatch(f"[{_CJK}]{{2,4}}", part) and rest.lstrip().startswith(part) and not _NOT_A_NAME.search(part):
                start = kin.end() + skipped
                return raw[start:start + len(part)]
    after = _NAME_AFTER.match(raw, kin.end())
    name = after["told"] or after["name"] or ""
    if not name:
        before = _NAME_BEFORE.fullmatch(raw, 0, kin.start())
        name = next(filter(None, before.groups())) if before else ""
    titled = name[1:] if re.match(f"[{_CJK}](?:太太|先生|小姐|媽媽|伯伯|阿姨|老師|奶奶|爺爺)$", name) else ""
    return "" if _NOT_A_NAME.search(name[:1] if titled else name) else name


class _Person:
    def __init__(self, relation: str, name: str):
        self.relation, self.name, self.names = relation, name, {name} - {""}
        self.notes: list[tuple[str, str]] = []

    def is_called(self, name: str) -> bool:
        """李志明 is 志明."""
        return any(one == name or (min(len(one), len(name)) > 1 and abs(len(one) - len(name)) == 1
                                   and (one.endswith(name) or name.endswith(one))) for one in self.names)

    def named_in(self, raw: str) -> bool:
        return any(re.search(rf"\b{re.escape(name)}\b", raw) if name.isascii() else name in raw for name in self.names)


def _other(people: list, relation: str) -> "_Person | None":
    """Who a relation word without a name means: the one known only so, else the only 女兒 there is. Not a 大女兒: where
    there is an eldest, there are others."""
    same = [person for person in people if person.relation == relation]
    unnamed = next((person for person in same if not person.name), None)
    return unnamed or (same[0] if relation and len(same) == 1 and not _MANY.search(relation) else None)


def groups(facts: list[dict]) -> list[dict]:
    """The people, then the topics that have notes: {"kind", "relation", "name", "notes": [(kind, subject)]}, every note
    in each group it belongs to. A note about 淑芬 that names 美惠 is in both, and so is a visit of 美惠 under events."""
    facts = sorted((fact for fact in facts if fact["kind"] != "name"), key=lambda fact: fact["created_at"], reverse=True)
    people: list[_Person] = []
    unnamed, about = [], {}
    for fact in facts:
        if fact["kind"] != "person":
            continue
        key = (fact["kind"], fact["subject"])
        raw, folded = _forms(fact["text"])
        kin = _KIN.search(folded)
        relation = _relation(kin.group()) if kin else ""
        name = _name_beside(raw, folded, kin, fact["subject"]) if kin else ""
        if not name:
            unnamed.append((key, raw, relation))
            continue
        person = next((one for one in people if _base(one.relation) == _base(relation) and one.is_called(name)), None)
        if person is None:
            people.append(person := _Person(relation, name))
        person.names.add(name)
        person.name, person.relation = max(person.name, name, key=len), max(person.relation, relation, key=len)
        about[key] = person
    named = list(people)
    for key, raw, relation in unnamed:
        person = next((one for one in named if one.named_in(raw) and (not relation or _base(one.relation) == _base(relation))), None)
        person = person or _other(people, relation)
        if person is None:
            people.append(person := _Person(relation, ""))
        about[key] = person
    for fact in facts:
        key = (fact["kind"], fact["subject"])
        raw, folded = _forms(fact["text"])
        found = [about[key]] if key in about else []
        found += [person for person in people if person.named_in(raw)]
        for kin in _KIN.finditer(folded):
            if _OWN.search(folded[:kin.start()]) and not _name_beside(raw, folded, kin, fact["subject"]):
                found.append(_other(people, _relation(kin.group())))
        for person in dict.fromkeys(found):
            if person is not None:
                person.notes.append(key)
    result = [{"kind": "person", "relation": person.relation, "name": person.name, "notes": person.notes} for person in people]
    for topic in TOPICS:
        keys = [(fact["kind"], fact["subject"]) for fact in facts if fact["kind"] == topic]
        if keys:
            result.append({"kind": topic, "relation": "", "name": "", "notes": keys})
    return result
