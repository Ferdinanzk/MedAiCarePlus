"""小慈's own log on the server (2 Dec 2026).

The medcare-robot-log service on the robot sends its system journal (motor controller, robot app, Wi-Fi, kernel power
warnings) and a once-a-second motor reading through POST /api/device/logs, the same tunnel the robot app uses, so the
lines reach the laptop on any Wi-Fi and survive the robot being power-cycled. Each line carries an id made from its
journal cursor: a batch sent twice (an answer lost on the way back) is stored once. Kept RETENTION_DAYS days.
"""
import time

RETENTION_DAYS = 30
SWEEP_EVERY_SECONDS = 3600
MAX_MESSAGE = 4000
MAX_SOURCE = 60

INSERT_SQL = (
    "INSERT INTO robot_log (device_id, u_id, logged_at, source, priority, message, line_id, boot_id) "
    "SELECT $1::uuid, $2, to_timestamp(x.t), x.s, x.p, x.m, x.i, x.b "
    "FROM unnest($3::float8[], $4::text[], $5::int2[], $6::text[], $7::text[], $8::text[]) AS x(t, s, p, m, i, b) "
    "ON CONFLICT (device_id, line_id) DO NOTHING")
SWEEP_SQL = f"DELETE FROM robot_log WHERE received_at < NOW() - INTERVAL '{RETENTION_DAYS} days'"

_last_sweep = 0.0


def _clean(text: str, limit: int) -> str:
    """Postgres text cannot hold NUL; a line longer than the limit is cut, never refused (a refused line would
    hold the robot's queue)."""
    return text.replace("\x00", "")[:limit]


async def store(conn, device_id, u_id: int, lines: list[dict]) -> int:
    """Insert the lines (dicts with t, src, lvl, msg, id, boot); returns how many were new. Old lines are swept at
    most once an hour."""
    global _last_sweep
    stored = 0
    if lines:
        status = await conn.execute(
            INSERT_SQL, str(device_id), u_id,
            [float(line["t"]) for line in lines],
            [_clean(line["src"], MAX_SOURCE) or "-" for line in lines],
            [min(max(int(line["lvl"]), 0), 7) for line in lines],
            [_clean(line["msg"], MAX_MESSAGE) for line in lines],
            [line["id"] for line in lines],
            [line.get("boot") for line in lines])
        stored = int(str(status).rsplit(" ", 1)[-1])   # "INSERT 0 <n>"
    now = time.monotonic()
    if now - _last_sweep >= SWEEP_EVERY_SECONDS:
        _last_sweep = now
        await conn.execute(SWEEP_SQL)
    return stored
