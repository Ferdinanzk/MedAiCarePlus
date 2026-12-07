"""Medicine display names for a patient's doses."""


async def dose_medicine_names(conn, u_id, intk_ids) -> str:
    """Return names in intake ID order, joined for notices; empty when none match."""
    meds = await conn.fetch(
        "SELECT m.med_name FROM intake i JOIN medication m ON m.med_id = i.med_id "
        "WHERE i.u_id = $1 AND i.intk_id = ANY($2::int[]) ORDER BY i.intk_id",
        u_id, list(intk_ids))
    return "、".join(row["med_name"] for row in meds)
