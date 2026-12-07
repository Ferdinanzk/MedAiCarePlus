"""Session compatibility with the pre-refactor serializer and ownership guard."""
import asyncio
from pathlib import Path
import re

import pytest
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from itsdangerous import BadSignature, SignatureExpired, TimestampSigner, URLSafeTimedSerializer

from app.config import SECRET_KEY
from app import dependencies
from app.routers import api_auth, auth
from app.services import session_tokens


CHECKERS = (dependencies._unsign_face_token, api_auth._unsign, auth._unsign)
PAYLOAD = {"u_id": 7, "name": "Pearl"}


def test_session_values_are_unchanged():
    assert session_tokens.SESSION_MAX_AGE == 28800
    assert session_tokens.SESSION_COOKIE == "medai_session"


@pytest.mark.parametrize("age", [0, session_tokens.SESSION_MAX_AGE - 1,
                                 session_tokens.SESSION_MAX_AGE, session_tokens.SESSION_MAX_AGE + 1])
def test_old_and_new_sessions_cross_check_at_expiry(monkeypatch, age):
    # All three old checkers and all old issuers used precisely this constructor.
    old = URLSafeTimedSerializer(SECRET_KEY)
    issued_at = 1_800_000_000
    monkeypatch.setattr(TimestampSigner, "get_timestamp", lambda self: issued_at)
    tokens = [issuer(PAYLOAD) for issuer in (old.dumps, api_auth._sign, auth._sign, session_tokens.dump)]
    assert len(set(tokens)) == 1  # payload, signing parameters and wire format are unchanged
    monkeypatch.setattr(TimestampSigner, "get_timestamp", lambda self: issued_at + age)
    for token in tokens:
        if age <= session_tokens.SESSION_MAX_AGE:
            assert old.loads(token, max_age=session_tokens.SESSION_MAX_AGE) == PAYLOAD
            assert session_tokens.load(token) == PAYLOAD
            for checker in CHECKERS:
                assert checker(token) == PAYLOAD
        else:
            with pytest.raises(SignatureExpired):
                old.loads(token, max_age=session_tokens.SESSION_MAX_AGE)
            with pytest.raises(SignatureExpired):
                session_tokens.load(token)
            for checker in CHECKERS:
                assert checker(token) is None


@pytest.mark.parametrize("kind", ["corrupt", "wrong-secret", "ticket", "device"])
def test_invalid_and_other_token_kinds_still_refused(kind):
    if kind == "corrupt":
        token = session_tokens.dump(PAYLOAD)
        payload, timestamp, signature = token.rsplit(".", 2)
        signature = ("A" if signature[0] != "A" else "B") + signature[1:]
        token = ".".join((payload, timestamp, signature))
    elif kind == "wrong-secret":
        token = URLSafeTimedSerializer(SECRET_KEY + "-different").dumps(PAYLOAD)
    elif kind == "ticket":
        token = auth._ticket_signer.dumps("pearl")
    else:
        token = URLSafeTimedSerializer(SECRET_KEY, salt="reachy-device").dumps(PAYLOAD)
    with pytest.raises(BadSignature):
        URLSafeTimedSerializer(SECRET_KEY).loads(token, max_age=session_tokens.SESSION_MAX_AGE)
    with pytest.raises(BadSignature):
        session_tokens.load(token)
    for checker in CHECKERS:
        assert checker(token) is None
    with pytest.raises(HTTPException) as exc:
        asyncio.run(dependencies.get_current_user(HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)))
    assert (exc.value.status_code, exc.value.detail) == (401, "Invalid or expired token")


def test_sessions_are_not_face_login_tickets():
    for issuer in (api_auth._sign, auth._sign, session_tokens.dump):
        with pytest.raises(BadSignature):
            auth._ticket_signer.loads(issuer(PAYLOAD), max_age=auth.TICKET_MAX_AGE)


@pytest.mark.parametrize("age", [600, 601])
def test_account_deletion_keeps_shorter_freshness(monkeypatch, age):
    issued_at = 1_800_000_000
    monkeypatch.setattr(TimestampSigner, "get_timestamp", lambda self: issued_at)
    token = session_tokens.dump(PAYLOAD)
    monkeypatch.setattr(TimestampSigner, "get_timestamp", lambda self: issued_at + age)
    assert session_tokens.load(token) == PAYLOAD
    if age == 600:
        assert session_tokens.load(token, max_age=600) == PAYLOAD
    else:
        with pytest.raises(SignatureExpired):
            session_tokens.load(token, max_age=600)


def test_session_tokens_have_one_owner():
    root = Path(__file__).resolve().parents[1]
    owner = root / "app/services/session_tokens.py"
    # Text scanning also covers comments and works for the non-Python ML stub file.
    copies = re.compile(r"\b60\s*\*\s*60\s*\*\s*8\b|\b28_?800\b|medai_session")
    # Other token kinds may construct serializers only with their own explicit salt.
    default_signer = re.compile(r"URLSafeTimedSerializer\(\s*SECRET_KEY\s*\)")
    violations = []
    for path in sorted((root / "app").rglob("*.py")):
        if path == owner:
            continue
        source = path.read_text(encoding="utf-8-sig")
        for pattern in (copies, default_signer):
            for match in pattern.finditer(source):
                line = source.count("\n", 0, match.start()) + 1
                violations.append(f"{path.relative_to(root)}:{line}: {match.group()}")
    assert not violations, "Session policy belongs in session_tokens.py:\n" + "\n".join(violations)
