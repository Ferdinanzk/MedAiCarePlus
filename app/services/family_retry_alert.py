"""Family help after the robot reports its retry limit; no server retry policy.

Owns outcome selection and text. Queue in the status transaction, like the
robot-offline notice; the outbox owns verified contact selection and delivery.
"""

from app.services import consent_service, outbox
from app.services.dose_medicine import dose_medicine_names


async def enqueue(conn, task, detail: dict | None) -> int:
    outcomes = (detail or {}).get("outcomes")
    if not isinstance(outcomes, dict):
        return 0
    dose_ids = [intk_id for intk_id in task["intk_ids"]
                if outcomes.get("family") == "retry_limit" or outcomes.get(str(intk_id)) == "retry_limit"]
    if not dose_ids:
        return 0
    state = await consent_service.fetch_state(conn, task["u_id"])
    if not consent_service.is_current(state, "core"):
        return 0
    name = await conn.fetchval('SELECT name FROM "user" WHERE u_id = $1', task["u_id"]) or "您"
    names = await dose_medicine_names(conn, task["u_id"], dose_ids)
    text = (f"{name}的藥（{names}）家人回覆還沒吃，小慈已請{name}再吃藥。"
            f"小慈剛剛跟{name}說會請家人來幫忙，請您協助{name}吃藥。")
    return await outbox.enqueue_to_contacts(
        conn, task["u_id"], kind="missed_alert", priority=1,
        messages=[{"type": "text", "text": text}],
        dedupe_prefix=f"family_retry_limit:{task['task_id']}", contact_flag="notify_missed")
