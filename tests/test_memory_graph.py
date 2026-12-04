import asyncio
from datetime import date, datetime, timedelta, timezone
import sys
import types
from uuid import uuid4

_asyncpg_stub = types.ModuleType("asyncpg")
_asyncpg_stub.Pool = object
sys.modules.setdefault("asyncpg", _asyncpg_stub)

from app.services import memory_graph


NOW = datetime(2026, 11, 18, 10, tzinfo=timezone.utc)


def fact(kind, subject, text, days_ago=0, *, source="patient", conversation_id=None, event_date=None):
    return {"memory_id": uuid4(), "kind": kind, "subject": subject, "text": text,
            "source": source, "created_at": NOW - timedelta(days=days_ago),
            "conversation_id": conversation_id, "event_date": event_date}


class Conn:
    def __init__(self, current=(), rows=None):
        self.current = list(current)
        self.rows = list(rows if rows is not None else current)

    async def fetch(self, query, *args):
        if query == memory_graph.memory.USABLE_FACTS_SQL:
            return sorted(self.rows, key=lambda row: (row["kind"], row["subject"], row["source"] != "patient",
                                                       -row["created_at"].timestamp()))
        if "min(created_at) AS first_said_at" in query:
            by_key = {}
            for row in self.rows:
                key = (row["kind"], row["subject"])
                value = by_key.setdefault(key, {"kind": key[0], "subject": key[1],
                                                "first_said_at": row["created_at"],
                                                "last_said_at": row["created_at"], "mentions": 0})
                value["first_said_at"] = min(value["first_said_at"], row["created_at"])
                value["last_said_at"] = max(value["last_said_at"], row["created_at"])
                value["mentions"] += 1
            return list(by_key.values())
        if "conversation_id IS NOT NULL ORDER BY created_at DESC" in query:
            return [row for row in self.rows if row.get("conversation_id") is not None]
        if "WHERE u_id = $1 AND kind <> 'name' ORDER BY created_at DESC" in query:
            return self.rows
        raise AssertionError(query)


def test_recall_ranks_daughter_note_first_and_empty_query_is_newest_first():
    daughter = fact("person", "daughter", "女兒週末不會回來看我", 0)
    chocolate = fact("routine", "chocolate", "每天吃巧克力", 1)
    details = {("person", "daughter"): {"first_said_at": daughter["created_at"],
                                         "last_said_at": daughter["created_at"], "mentions": 1},
               ("routine", "chocolate"): {"first_said_at": chocolate["created_at"],
                                           "last_said_at": chocolate["created_at"], "mentions": 1}}
    ranked = memory_graph.rank([chocolate, daughter], {}, details, "我的女兒會不會回來", date(2026, 11, 18))
    assert ranked[0]["text"] == "女兒週末不會回來看我"
    assert ranked[0]["said_on"] == "11/18"
    empty = memory_graph.rank([daughter, chocolate], {}, details, "", date(2026, 11, 18))
    assert [item["text"] for item in empty] == [daughter["text"], chocolate["text"]]


def test_recall_uses_older_daughter_note_when_newer_row_is_a_question():
    older = fact("person", "daughter", "女兒這週末又不能回來了，下個月再回來", 1, source="chat")
    question = fact("person", "daughter", "女兒會不會回來", source="chat")
    result = asyncio.run(memory_graph.recall(Conn([question], rows=[question, older]), 7, "我的女兒會不會回來"))
    assert result and result[0]["text"] == older["text"]


def test_generic_child_query_recalls_daughter_and_grandson_notes():
    daughter = fact("person", "daughter", "女兒在高雄當老師")
    grandson = fact("person", "grandson", "孫子最近在準備考試", 1)
    notes = asyncio.run(memory_graph.recall(Conn([daughter, grandson]), 7, "我孩子最近忙什麼"))
    assert {note["text"] for note in notes} >= {daughter["text"], grandson["text"]}


def test_recall_includes_up_to_three_prior_in_use_versions():
    current = fact("like", "walking", "現在喜歡傍晚散步", 0)
    older = [fact("like", "walking", f"以前版本{i}", i) for i in range(1, 5)]
    rows = [current, *older]
    ranked = memory_graph.rank([current], {("like", "walking"): rows},
                               {("like", "walking"): {"first_said_at": older[-1]["created_at"],
                                                         "last_said_at": NOW, "mentions": 5}},
                               "散步", date(2026, 11, 18))
    assert [item["text"] for item in ranked[0]["earlier"]] == [row["text"] for row in older[:3]]
    assert ranked[0]["mentions"] == 5


def test_graph_has_hubs_mentions_and_same_chat_links():
    chat = uuid4()
    person = fact("person", "daughter", "女兒是我的家人", source="chat", conversation_id=chat)
    like = fact("like", "eating", "女兒陪我吃巧克力", source="chat", conversation_id=chat)
    result = asyncio.run(memory_graph.graph(Conn([person, like]), 7))
    assert {node["id"] for node in result["nodes"]} >= {"me", "person:daughter", "group:likes",
                                                         str(person["memory_id"]), str(like["memory_id"])}
    assert {link["type"] for link in result["links"]} >= {"has", "about", "mentions", "same_chat"}
    assert {"source": str(like["memory_id"]), "target": "person:daughter", "type": "mentions"} in result["links"]


def test_graph_caps_fact_nodes_at_forty():
    current = [fact("like", f"like_{i}", f"喜歡散步{i}", i) for i in range(41)]
    result = asyncio.run(memory_graph.graph(Conn(current), 7))
    ids = {str(row["memory_id"]) for row in current}
    fact_nodes = [node for node in result["nodes"] if node["id"] in ids]
    assert len(fact_nodes) == 40
    assert fact_nodes[0]["id"] == str(current[0]["memory_id"])
