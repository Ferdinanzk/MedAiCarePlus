"""What a person saves is added once, however often the page has to ask. The only owner of that rule.

The web pages reach this laptop through a tunnel that loses answers. A page without an answer cannot know whether its
medicine, refill or renewal was stored, and a second request would add it again. So the page gives each thing a person
saves an id of its own and keeps it for every retry; the id is written in the same transaction as the thing itself. A
second request with the same id gets the answer of the first, and waits for it when the first is still at work.

Only for calls that ADD something. A change that writes the same values again (an edit, stop, resume, delete) needs no id.
Calls without an id (older pages) work as before."""

import json
from collections.abc import Awaitable, Callable
from uuid import UUID

#: Longer than any page stays open with an unanswered save in it: an id that is forgotten would add the thing again.
KEEP_DAYS = 400


class IdUsed(Exception):
    """The id belongs to something else the same person saved: 409."""


async def save_once(conn, u_id: int, request_id: UUID | None, kind: str, work: Callable[[], Awaitable[dict]]) -> dict:
    """The answer of `work`, which is done at most once for this person and id.

    The caller owns the transaction; `kind` names what is added, and to which medicine. When `work` raises, the
    transaction takes the id away again, so the same request can still be done."""
    if request_id is None:
        return await work()
    # Waits here while another transaction holds the same id: it inserts when that one fails, and does nothing when it
    # was stored.
    mine = await conn.fetchval(
        "INSERT INTO saved_request (u_id, request_id, kind) VALUES ($1, $2, $3) ON CONFLICT DO NOTHING RETURNING TRUE",
        u_id, request_id, kind)
    if not mine:
        saved = await conn.fetchrow("SELECT kind, answer FROM saved_request WHERE u_id = $1 AND request_id = $2", u_id, request_id)
        if saved["kind"] != kind:
            raise IdUsed
        return json.loads(saved["answer"])
    answer = await work()
    await conn.execute("UPDATE saved_request SET answer = $3 WHERE u_id = $1 AND request_id = $2", u_id, request_id, json.dumps(answer))
    return answer


async def forget_old(conn) -> None:
    await conn.execute("DELETE FROM saved_request WHERE created_at < NOW() - make_interval(days => $1)", KEEP_DAYS)
