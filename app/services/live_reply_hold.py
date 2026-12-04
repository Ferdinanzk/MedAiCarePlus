"""Admin-controlled safety pause before forwarding the first audio of a GPT-Live reply."""
import json
import logging

log = logging.getLogger(__name__)
STATE_KEY = "live_reply_hold_off"
_hold = True


def enabled() -> bool:
    return _hold


async def load(conn) -> None:
    global _hold
    try:   # a read that fails keeps the pause on (fail safe) and never stops the start
        raw = await conn.fetchval("SELECT value FROM ops_state WHERE key = $1", STATE_KEY)
    except Exception as error:
        log.warning("ops_state %s could not be read (%s); keeping the GPT-Live safety pause enabled",
                    STATE_KEY, type(error).__name__)
        _hold = True
        return
    if raw is None:
        _hold = True
        return
    try:
        data = json.loads(raw)
        if data != {"hold": False}:
            raise ValueError("unexpected value")
    except (ValueError, TypeError):
        log.warning("ops_state %s is unreadable; keeping the GPT-Live safety pause enabled", STATE_KEY)
        _hold = True
        return
    _hold = False


async def set_enabled(conn, hold: bool, by_u_id: int, now) -> None:
    global _hold
    async with conn.transaction():
        await conn.execute(
            "INSERT INTO live_reply_hold_log (hold, changed_by, changed_at) VALUES ($1, $2, $3)",
            hold, by_u_id, now)
        if hold:
            await conn.execute("DELETE FROM ops_state WHERE key = $1", STATE_KEY)
        else:
            await conn.execute(
                "INSERT INTO ops_state (key, value) VALUES ($1, $2) ON CONFLICT (key) DO UPDATE SET "
                "value = EXCLUDED.value, updated_at = NOW()", STATE_KEY, json.dumps({"hold": False}))
    _hold = hold
