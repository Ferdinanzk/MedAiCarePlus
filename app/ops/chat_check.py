"""Grade real live chats from the database: was 小慈 fast, did it hear the patient right, and was any answer silenced?

    docker compose -p medcareai2 exec app python -m app.ops.chat_check              # live chats of the last 24 h
    docker compose -p medcareai2 exec app python -m app.ops.chat_check --id aeae6a52

Unit tests cannot measure the real robot, so this reads what every live chat already stores (conversation.live and each
turn's metrics) and prints, per chat:
- fast: the first sound of each played reply to a patient turn, after the patient stopped (metrics.live
  .first_audio_ms; a reply with no patient turn before it is timed from a stretch's start and not counted). People
  expect about 1 s and accept 2 s (Shiwa et al. 2008); a median over FAST_MEDIAN_MS fails, a reply over SLOW_REPLY_MS
  warns.
- silenced: replies never played (metrics.live.suppressed). One right after 小慈 began answering (its lead-in such as
  「好，我來看看喔。」 played) or right after the patient named 小慈 fails: that answer was owed (chat aeae6a52, 17 Nov
  2026). Any other is the attention gate keeping out of side talk, and only warns. Patient audio the sender dropped
  (live.audio_send.dropped_s, quiet frames first) warns.
- accurate: a named request the gate judged side talk at its onset, names taken back as sound-alikes, the patient
  saying the same thing twice in a row, and a fallback to the text chat all warn.
It prints turn ids and times, never the words. Exits 1 when any chat fails.
"""

import argparse
import asyncio
import json
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import asyncpg

from app import config
from app.services import attention

FAST_MEDIAN_MS = 2000
SLOW_REPLY_MS = 3000
REPEAT_SECONDS = 60

CHATS_SQL = """SELECT conversation_id, started_at, ended_at, end_reason, live FROM conversation
WHERE mode = 'live' AND started_at > $1 ORDER BY started_at"""
CHAT_SQL = """SELECT conversation_id, started_at, ended_at, end_reason, live FROM conversation
WHERE mode = 'live' AND conversation_id::text LIKE $1 || '%' ORDER BY started_at"""
TURNS_SQL = """SELECT turn_id, role, text, created_at, metrics FROM conversation_turn
WHERE conversation_id = $1 ORDER BY turn_id"""


def _json(value) -> dict:
    if isinstance(value, str):
        value = json.loads(value)
    return value if isinstance(value, dict) else {}


def _named(text: str) -> bool:
    return attention.has_name(text) or attention.sound_call(text) is not None


def _percentile(values: list[int], share: float) -> int:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(share * len(ordered)))]


def grade(chat: dict, turns: list[dict]) -> dict:
    """The findings for one chat: {"fast": stats or None, "findings": [(level, check, text, turn_ids)], "verdict"}."""
    live = _json(chat.get("live"))
    findings = []
    played, dropped, other, named_side, repeated = [], [], [], [], []
    previous, last_patient = None, None
    for turn in turns:
        metrics = _json(turn.get("metrics"))
        info = _json(metrics.get("live"))
        if turn["role"] == "reachy":
            if info.get("suppressed"):
                owed = previous is not None and (
                    (previous["role"] == "reachy" and not _json(_json(previous.get("metrics")).get("live"))
                     .get("suppressed")) or (previous["role"] == "patient" and _named(previous["text"])))
                (dropped if owed else other).append(turn["turn_id"])
            elif isinstance(info.get("first_audio_ms"), int) and previous is not None and previous["role"] == "patient":
                played.append(info["first_audio_ms"])   # timed from the patient's last words; else from a stretch start
        else:
            gate = _json(metrics.get("gate"))
            if gate.get("decision") == attention.SIDE and _named(turn["text"]):
                named_side.append(turn["turn_id"])
            if (last_patient is not None and turn["text"].strip() == last_patient["text"].strip()
                    and (turn["created_at"] - last_patient["created_at"]).total_seconds() <= REPEAT_SECONDS):
                repeated.append(turn["turn_id"])
            last_patient = turn
        previous = turn

    fast = None
    if played:
        fast = {"replies": len(played), "p50": _percentile(played, 0.5), "p90": _percentile(played, 0.9),
                "max": max(played)}
        if fast["p50"] > FAST_MEDIAN_MS:
            findings.append(("FAIL", "fast", f"median first sound {fast['p50'] / 1000:.1f} s, over "
                                             f"{FAST_MEDIAN_MS / 1000:.0f} s", []))
        slow = [ms for ms in played if ms > SLOW_REPLY_MS]
        if slow:
            findings.append(("WARN", "fast", f"{len(slow)} repl{'y' if len(slow) == 1 else 'ies'} over "
                                             f"{SLOW_REPLY_MS / 1000:.0f} s", []))
    if dropped:
        findings.append(("FAIL", "silenced", f"{len(dropped)} answer(s) never played right after 小慈 began answering "
                                             "or was named", dropped))
    if other:
        findings.append(("WARN", "silenced", f"{len(other)} repl(ies) to side talk never played (check they were "
                                             "side talk)", other))
    audio = _json(live.get("audio_send"))
    if audio.get("dropped_s"):
        findings.append(("WARN", "silenced", f"{audio['dropped_s']:.1f} s of the patient's audio dropped by the sender "
                                             "(quiet frames first)", []))
    if named_side:
        findings.append(("WARN", "accurate", f"{len(named_side)} named request(s) judged side talk at onset",
                         named_side))
    names = _json(live.get("attention")).get("false_names")
    if names:
        findings.append(("WARN", "accurate", f"{names} name(s) taken back as sound-alikes", []))
    if repeated:
        findings.append(("WARN", "accurate", f"the patient said the same thing twice {len(repeated)} time(s)",
                         repeated))
    if live.get("fallback_reason"):
        findings.append(("WARN", "accurate", f"fell back to the text chat ({live['fallback_reason']})", []))
    verdict = "FAIL" if any(level == "FAIL" for level, *_ in findings) else (
        "WARN" if findings else "OK")
    return {"fast": fast, "findings": findings, "verdict": verdict}


def report(chat: dict, turns: list[dict], result: dict) -> list[str]:
    zone = ZoneInfo(config.MEDCARE_TIMEZONE)
    times = {turn["turn_id"]: turn["created_at"].astimezone(zone).strftime("%H:%M:%S") for turn in turns}
    started = chat["started_at"].astimezone(zone)
    minutes = ((chat["ended_at"] - chat["started_at"]).total_seconds() / 60) if chat.get("ended_at") else None
    head = (f"{str(chat['conversation_id'])[:8]}  {started:%m-%d %H:%M}  "
            f"{f'{minutes:.1f} min' if minutes is not None else 'open'}  {chat.get('end_reason') or '-'}  "
            f"{len(turns)} turns, {_json(chat.get('live')).get('stretches', 0)} stretches")
    lines = [head]
    fast = result["fast"]
    lines.append("  fast:      " + (f"{fast['replies']} replies played, first sound p50 {fast['p50'] / 1000:.1f} s, "
                                    f"p90 {fast['p90'] / 1000:.1f} s, max {fast['max'] / 1000:.1f} s"
                                    if fast else "no played reply with a timing"))
    for level, check, text, turn_ids in result["findings"]:
        where = " (turns " + ", ".join(f"{t} {times.get(t, '?')}" for t in turn_ids) + ")" if turn_ids else ""
        lines.append(f"  {check + ':':<10} {level} {text}{where}")
    lines.append(f"  verdict:   {result['verdict']}")
    return lines


async def run(chat_id: str | None, hours: float) -> bool:
    conn = await asyncpg.connect(config.DATABASE_URL)
    try:
        if chat_id:
            chats = await conn.fetch(CHAT_SQL, chat_id)
        else:
            chats = await conn.fetch(CHATS_SQL, datetime.now(ZoneInfo("UTC")) - timedelta(hours=hours))
        failed = False
        for chat in chats:
            turns = [dict(row) for row in await conn.fetch(TURNS_SQL, chat["conversation_id"])]
            result = grade(dict(chat), turns)
            failed = failed or result["verdict"] == "FAIL"
            print("\n".join(report(dict(chat), turns, result)), end="\n\n")
        if not chats:
            print("No live chat found.")
        return not failed
    finally:
        await conn.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--id", help="a conversation id or its first characters")
    parser.add_argument("--hours", type=float, default=24.0, help="live chats started in the last N hours")
    args = parser.parse_args()
    try:
        ok = asyncio.run(run(args.id, args.hours))
    except Exception as error:   # its text may hold words or ids of others: the class name only
        print(f"Check failed ({type(error).__name__}).")
        raise SystemExit(2)
    raise SystemExit(0 if ok else 1)


if __name__ == "__main__":
    main()
