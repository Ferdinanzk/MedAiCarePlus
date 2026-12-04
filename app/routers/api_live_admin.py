"""Admin controls for GPT-Live's pre-reply safety pause."""
import datetime
import logging

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, StrictBool

from app.database import get_pool
from app.dependencies import require_admin
from app.services import live_reply_hold

log = logging.getLogger(__name__)
router = APIRouter()


class HoldBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    hold: StrictBool


@router.get("/api/admin/live/hold")
async def get_hold(admin: dict = Depends(require_admin)):
    return {"hold": live_reply_hold.enabled()}


@router.put("/api/admin/live/hold")
async def put_hold(body: HoldBody, admin: dict = Depends(require_admin)):
    async with get_pool().acquire() as conn:
        await live_reply_hold.set_enabled(conn, body.hold, admin["u_id"], datetime.datetime.now(datetime.timezone.utc))
    log.info("GPT-Live reply safety pause %s by user %s", "enabled" if body.hold else "disabled", admin["u_id"])
    return {"hold": live_reply_hold.enabled()}
