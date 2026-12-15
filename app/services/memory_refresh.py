"""The patient's memory notes changed on the web (added, corrected or deleted: routers/api_memory.py): a live chat
running now gets the new notes at once (LiveRelay.use_memory). The user, 8 Dec 2026: "after editing a memory it should
automatically renew xiaoci's memory ... so xiaoci can remember".

Today's text chat needs nothing: it builds the notes again for every turn (memory.build_block), and every new chat
reads them at its start. The block is built here exactly as the live chat's start builds it (same function, the chat's
own language and follow-up), only while memory consent is current."""

import logging

from app.database import get_pool
from app.services import consent_service, memory

log = logging.getLogger(__name__)


async def changed(u_id: int) -> None:
    """Never raises: the edit itself is stored already, and the next chat reads the notes afresh anyway. Two edits
    close together are built and handed over one at a time (the relay's memory_lock), so the later read, which sees
    both edits, is always the one the chat keeps (Codex review of 8 Dec 2026)."""
    from app.routers import api_device   # here, not at the top: api_device imports the services beside this one
    relay = api_device._live_chats.get(u_id)
    if relay is None or not relay.uses_memory:
        return
    async with relay.memory_lock:
        try:
            if not memory.consent_current(await consent_service.get_state(u_id)):
                return
            async with get_pool().acquire() as conn:
                block = await memory.build_block(conn, u_id, relay.language, relay.followup_memory_id,
                                                 memory.local_today())
        except Exception:
            log.exception("live chat of patient %s: the changed memory notes could not be read", u_id)
            return
        relay.use_memory(block)
    log.info("live chat of patient %s: memory notes renewed after an edit on the web", u_id)
