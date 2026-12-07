"""Shared face/bearer and legacy-cookie sessions; login tickets use a separate salt."""
from itsdangerous import URLSafeTimedSerializer

from app.config import SECRET_KEY

SESSION_COOKIE = "medai_session"
SESSION_MAX_AGE = 60 * 60 * 8  # 8 hours

_signer = URLSafeTimedSerializer(SECRET_KEY)


def dump(data: dict) -> str:
    return _signer.dumps(data)


def load(token: str, *, max_age: int = SESSION_MAX_AGE) -> dict:
    """Let callers handle signature errors; account deletion requires a fresher session."""
    return _signer.loads(token, max_age=max_age)
