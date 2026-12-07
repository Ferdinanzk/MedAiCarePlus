from fastapi import HTTPException, Depends
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from itsdangerous import BadSignature
from app.config import ADMIN_USER_IDS
from app.database import get_pool
from app.services import consent_service, session_tokens

security = HTTPBearer(auto_error=False)


def _unsign_face_token(token: str) -> dict | None:
    try:
        return session_tokens.load(token)
    except BadSignature:
        return None


async def get_current_user(credentials: HTTPAuthorizationCredentials = Depends(security)) -> dict:
    if not credentials or not credentials.credentials:
        raise HTTPException(status_code=401, detail="Authorization header missing")
    face_data = _unsign_face_token(credentials.credentials)
    if face_data and face_data.get("u_id"):
        return {"u_id": face_data["u_id"], "name": face_data.get("name", "")}
    raise HTTPException(status_code=401, detail="Invalid or expired token")


async def resolve_u_id(user: dict) -> int | None:
    """Resolve the local ID; callers keep their own not-found responses."""
    # Face-auth tokens carry u_id directly
    if "u_id" in user:
        return user["u_id"]
    # Supabase tokens need lookup by supabase_id
    pool = get_pool()
    async with pool.acquire() as conn:
        return await conn.fetchval(
            'SELECT u_id FROM "user" WHERE supabase_id = $1 AND user_active = TRUE',
            user.get("sub"),
        )


async def get_consented_user(user: dict = Depends(get_current_user)) -> dict:
    state = await consent_service.get_state(user["u_id"])
    if not consent_service.is_current(state, "core"):
        raise HTTPException(status_code=403, detail="consent_required")
    return user


async def require_admin(user: dict = Depends(get_consented_user)) -> dict:
    """The LINE reminder switch's only gate: the account number is listed in ADMIN_USER_IDS."""
    if user["u_id"] not in ADMIN_USER_IDS:
        raise HTTPException(status_code=403, detail="admin_only")
    return user
