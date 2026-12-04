"""Date and relationship views derived from the patient's existing memory rows."""

from collections import defaultdict
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from app import config
from app.services import memory


def said_on(ts) -> str:
    """Format a stored timestamp as M/D in the configured care timezone."""
    if ts is None:
        return ""
    if isinstance(ts, date) and not isinstance(ts, datetime):
        local = ts
    else:
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=ZoneInfo(config.MEDCARE_TIMEZONE))
        local = ts.astimezone(ZoneInfo(config.MEDCARE_TIMEZONE)).date()
    return f"{local.month}/{local.day}"


def _iso(value):
    return value.isoformat() if value is not None and hasattr(value, "isoformat") else value


async def fact_dates(conn, u_id: int) -> dict[tuple[str, str], dict]:
    rows = await conn.fetch(
        "SELECT kind, subject, min(created_at) AS first_said_at, max(created_at) AS last_said_at, "
        "count(*) AS mentions FROM patient_memory WHERE u_id = $1 GROUP BY kind, subject", u_id)
    return {(row["kind"], row["subject"]): {
        "first_said_at": row["first_said_at"], "last_said_at": row["last_said_at"], "mentions": row["mentions"]
    } for row in rows}


def _relation_words(text: str) -> set[str]:
    return {match.group(0) for match in memory._RELATION.finditer(memory._fold(text))}


def _first_relation_word(text: str) -> str:
    match = memory._RELATION.search(memory._fold(text))
    return match.group(0) if match else ""


_GENERIC_CHILD_WORDS = {"孩子", "小孩", "子女", "兒女", "kid", "kids", "child", "children"}
_CHILD_RELATIONS = {"兒子", "女兒", "孫子", "孫女", "孫兒", "孫仔", "孫媳", "孫輩", "外孫", "內孫", "曾孫",
                    "長子", "長女", "次子", "次女", "么兒", "么女", "獨子", "son", "daughter", "grandson",
                    "granddaughter", "grandchild", "grandchildren"}


def _query_relations(text: str) -> set[str]:
    relations = _relation_words(text)
    if relations & _GENERIC_CHILD_WORDS:
        relations.update(_CHILD_RELATIONS)
    return relations


def _tokens(value: str) -> set[str]:
    folded = memory._fold(value)
    cjk_pairs = {run[i:i + 2] for run in memory._CJK_RUN.findall(folded)
                 for i in range(len(run) - 1)}
    words = set(memory._LATIN_WORD.findall(folded))
    return cjk_pairs | words


def _timestamp(value):
    if isinstance(value, datetime):
        return value
    return datetime.min


def rank(facts, history, dates, query, today):
    """Rank current candidate rows; pure so retrieval behavior can be tested without a database."""
    folded_query = memory._fold(query or "")
    query_relations = _query_relations(folded_query)
    query_tokens = _tokens(folded_query)
    ranked = []
    for fact in facts:
        key = (fact["kind"], fact["subject"])
        details = dates.get(key, {})
        timestamp = details.get("last_said_at") or fact.get("created_at")
        # History may supply an exact last date where the dates aggregate was unavailable to a pure caller.
        score = 0
        if folded_query:
            content = f"{fact.get('text', '')} {fact.get('subject', '').replace('_', ' ')}"
            score += 12 * len(query_relations & _relation_words(content))
            score += 2 * len(query_tokens & _tokens(content))
            if details.get("last_said_at") and isinstance(today, date):
                try:
                    age = today - details["last_said_at"].astimezone(ZoneInfo(config.MEDCARE_TIMEZONE)).date()
                    if timedelta(0) <= age <= timedelta(days=14):
                        score += 1
                except (AttributeError, TypeError, ValueError):
                    pass
            score += min(int(details.get("mentions") or 0), 10) * 0.1
            if score <= 0:
                continue
        current_time = _timestamp(fact.get("created_at"))
        earlier_rows = [row for row in history.get(key, ())
                        if row.get("memory_id") != fact.get("memory_id")
                        and _timestamp(row.get("created_at")) < current_time
                        and memory.in_use(row)]
        earlier_rows.sort(key=lambda row: _timestamp(row.get("created_at")), reverse=True)
        earlier = [{"text": row["text"], "said_on": said_on(row.get("created_at"))}
                   for row in earlier_rows[:3]]
        ranked.append((score, _timestamp(timestamp), {
            "kind": fact["kind"], "subject": fact["subject"], "text": fact["text"],
            "said_on": said_on(fact.get("created_at")),
            "first_said_on": said_on(details.get("first_said_at") or fact.get("created_at")),
            "mentions": int(details.get("mentions") or 1), "event_date": _iso(fact.get("event_date")),
            "earlier": earlier,
        }))
    ranked.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return [item[2] for item in ranked]


async def recall(conn, u_id: int, query: str, *, limit: int = 5) -> list[dict]:
    candidates = [fact for fact in await memory.usable_facts(conn, u_id) if fact["kind"] != "name"]
    rows = await conn.fetch(
        "SELECT memory_id, kind, subject, text, event_date, source, created_at FROM patient_memory "
        "WHERE u_id = $1 AND kind <> 'name' ORDER BY created_at DESC", u_id)
    history = defaultdict(list)
    for row in rows:
        item = dict(row)
        if memory.in_use(item):
            history[(item["kind"], item["subject"])].append(item)
    dates = await fact_dates(conn, u_id)
    return rank(candidates, history, dates, query, memory.local_today())[:max(0, limit)]


async def graph(conn, u_id: int) -> dict:
    facts = [fact for fact in await memory.usable_facts(conn, u_id) if fact["kind"] != "name"]
    facts.sort(key=lambda fact: _timestamp(fact.get("created_at")), reverse=True)
    # Bound graph payload size: facts after the newest 40 are omitted, along with their fact links.
    facts = facts[:40]
    dates = await fact_dates(conn, u_id)
    rows = await conn.fetch(
        "SELECT kind, subject, text, source, conversation_id, created_at FROM patient_memory "
        "WHERE u_id = $1 AND conversation_id IS NOT NULL ORDER BY created_at DESC", u_id)
    by_chat = defaultdict(list)
    for row in rows:
        item = dict(row)
        if item["kind"] != "name" and memory.in_use(item):
            by_chat[item["conversation_id"]].append((item["kind"], item["subject"]))

    persons = [fact for fact in facts if fact["kind"] == "person"]
    person_relation = {}
    nodes = [{"id": "me", "kind": "me"}]
    links = []
    hubs = {}
    for fact in persons:
        subject = fact["subject"]
        relation = _first_relation_word(fact["text"])
        hub_id = f"person:{subject}"
        hubs[("person", subject)] = hub_id
        person_relation[subject] = relation
        nodes.append({"id": hub_id, "kind": "person_hub",
                      "label": relation or subject.replace("_", " ")})
        links.append({"source": "me", "target": hub_id, "type": "has"})
    if any(fact["kind"] in ("like", "routine") for fact in facts):
        hubs[("group", "likes")] = "group:likes"
        nodes.append({"id": "group:likes", "kind": "group"})
        links.append({"source": "me", "target": "group:likes", "type": "has"})
    if any(fact["kind"] == "event" for fact in facts):
        hubs[("group", "events")] = "group:events"
        nodes.append({"id": "group:events", "kind": "group"})
        links.append({"source": "me", "target": "group:events", "type": "has"})

    fact_ids = {}
    for fact in facts:
        key = (fact["kind"], fact["subject"])
        memory_id = str(fact["memory_id"])
        fact_ids[key] = memory_id
        detail = dates.get(key, {})
        nodes.append({"id": memory_id, "kind": fact["kind"], "subject": fact["subject"],
                      "label": fact["text"], "first_said_at": _iso(detail.get("first_said_at")),
                      "last_said_at": _iso(detail.get("last_said_at") or fact.get("created_at")),
                      "mentions": int(detail.get("mentions") or 1),
                      "event_date": _iso(fact.get("event_date"))})
        hub = hubs.get(("person", fact["subject"])) if fact["kind"] == "person" else None
        if fact["kind"] in ("like", "routine"):
            hub = hubs.get(("group", "likes"))
        elif fact["kind"] == "event":
            hub = hubs.get(("group", "events"))
        if hub:
            links.append({"source": hub, "target": memory_id, "type": "about"})
        text_relations = _relation_words(fact["text"])
        for subject, relation in person_relation.items():
            if relation and relation in text_relations and subject != fact["subject"]:
                links.append({"source": memory_id, "target": hubs[("person", subject)], "type": "mentions"})

    pairs = set()
    for keys in by_chat.values():
        active = sorted({fact_ids[key] for key in keys if key in fact_ids})
        for index, left in enumerate(active):
            for right in active[index + 1:]:
                pair = (left, right)
                if pair not in pairs:
                    pairs.add(pair)
                    links.append({"source": left, "target": right, "type": "same_chat"})
    return {"nodes": nodes, "links": links}
