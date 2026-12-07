"""Due-dose SQL ownership and exact query compatibility."""

import ast
from pathlib import Path
import re


APP = Path(__file__).resolve().parents[1] / "app"


def test_due_dose_has_one_owner():
    copies = []
    pattern = re.compile(r"intake_stats\s*<>\s*'pending'\s+OR\s+(?:[\w{}]+\.)?intake_time_stamp\s*<=", re.I)
    for path in sorted(APP.rglob("*.py")):
        if path == APP / "services" / "adherence.py":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8-sig"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and pattern.search(node.value):
                copies.append(f"{path.relative_to(APP)}:{node.lineno}")
    assert not copies, f"Use adherence.due_dose_sql: {copies}"


def test_due_dose_queries_and_arguments_are_unchanged():
    import asyncio
    import datetime
    from app.config import MEDCARE_TIMEZONE
    from app.services import adherence, dose_emotion, insights

    class Conn:
        async def fetch(self, query, *args):
            self.query, self.args = query, args
            return []

    conn = Conn()
    now = datetime.datetime(2026, 12, 6, 12, tzinfo=datetime.timezone.utc)
    start, end = now - datetime.timedelta(days=7), now + datetime.timedelta(days=1)
    expected_args = (7, start, end, now, MEDCARE_TIMEZONE, now - datetime.timedelta(hours=1))
    asyncio.run(adherence.daily_counts(conn, 7, start, end, now))
    assert conn.query == ("""
        SELECT (i.intake_time_stamp AT TIME ZONE $5)::date AS day,
               COUNT(*) FILTER (WHERE i.intake_stats = 'taken')                AS taken,
               COUNT(*) FILTER (WHERE i.intake_stats = 'missed')               AS missed,
               COUNT(*) FILTER (WHERE i.intake_stats = 'skipped')              AS skipped,
               COUNT(*) FILTER (WHERE i.intake_stats = 'pending_confirmation') AS awaiting,
               COUNT(*) FILTER (WHERE i.intake_stats = 'pending')              AS overdue
        FROM intake i
        WHERE i.u_id = $1
          AND i.intake_time_stamp >= $2 AND i.intake_time_stamp < $3
          AND i.intake_time_stamp <= $4
          AND (i.intake_stats <> 'pending' OR i.intake_time_stamp <= $6)
        GROUP BY day
        ORDER BY day
        """)
    assert conn.args == expected_args
    asyncio.run(insights.fetch(conn, 7, start, end, now))
    assert conn.query == (f"""
SELECT i.intk_id, m.med_name, (i.intake_time_stamp AT TIME ZONE $5) AS local_time, i.intake_stats,
       best.dominant, best.dominant_score, best.basis, best.basis_samples, best.occluded_share
FROM intake i
JOIN medication m ON m.med_id = i.med_id
LEFT JOIN LATERAL (
    SELECT de.dominant, de.dominant_score, de.basis, de.basis_samples, de.occluded_share
    FROM dose_emotion de
    WHERE de.intk_id = i.intk_id AND de.u_id = i.u_id AND i.intake_stats IN ('taken', 'pending_confirmation')
      AND de.outcome IN ({", ".join(f"'{outcome}'" for outcome in dose_emotion.CHIP_OUTCOMES)})
    ORDER BY (de.basis = 'none'), de.created_at DESC
    LIMIT 1) best ON TRUE
WHERE i.u_id = $1
  AND i.intake_time_stamp >= $2 AND i.intake_time_stamp < $3
  AND i.intake_time_stamp <= $4
  AND (i.intake_stats <> 'pending' OR i.intake_time_stamp <= $6)
ORDER BY i.intake_time_stamp
""")
    assert conn.args == expected_args
