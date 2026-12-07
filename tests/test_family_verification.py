"""Pin family code generation at both endpoints and guard its owner."""

from pathlib import Path
import re
import sys
import types

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

_asyncpg_stub = types.ModuleType("asyncpg")
_asyncpg_stub.Pool = object
sys.modules.setdefault("asyncpg", _asyncpg_stub)

from app.dependencies import get_consented_user
from app.routers import api_family, api_notify
from app.services import family_verification


@pytest.mark.parametrize("creating", [True, False], ids=["create", "regenerate"])
def test_endpoints_store_and_return_the_same_code_shape(monkeypatch, creating):
    expected = "AZ09BY18"
    choices = iter(expected)
    alphabets = []
    calls = []

    def choice(alphabet):
        alphabets.append(alphabet)
        return next(choices)

    class Connection:
        async def fetchval(self, query, *args):
            calls.append((query, args))
            return 5

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    module = api_family if creating else api_notify
    pool = types.SimpleNamespace(acquire=Connection)
    monkeypatch.setattr(module, "get_pool", lambda: pool)
    monkeypatch.setattr(family_verification.secrets, "choice", choice)
    app = FastAPI()
    app.include_router(module.router)
    app.dependency_overrides[get_consented_user] = lambda: {"u_id": 1}
    with TestClient(app) as client:
        response = client.post(
            "/api/family/contacts" if creating else "/api/notify/generate-code",
            json={"name": " Family "} if creating else {"contact_id": 5},
        )

    assert response.status_code == 200
    assert response.json() == ({"id": 5, "code": expected, "name": "Family"}
                               if creating else {"code": expected})
    # Pin the original alphabet, its order, and exactly eight independent choices.
    assert alphabets == ["ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"] * 8
    assert len(response.json()["code"]) == 8
    assert set(response.json()["code"]) <= set(alphabets[0])
    assert len(calls) == 1
    query, args = calls[0]
    if creating:
        assert "INSERT INTO family_contacts" in query
        assert args == (1, "Family", "family", None, expected, True, True, False, True, True, False)
    else:
        assert "SET verification_code = $1, verified = FALSE" in query
        assert args == (expected, 5, 1)


def test_family_verification_generator_has_one_owner():
    root = Path(__file__).resolve().parents[1]
    owner = root / "app/services/family_verification.py"
    duplicates = []
    for path in sorted((root / "app").rglob("*.py")):
        if path == owner:
            continue
        source = path.read_text(encoding="utf-8-sig")
        # Catch the former function name, and renamed copies of its alphabet.
        if (re.search(r"\bdef\s+_generate_code\s*\(", source)
                or re.search(r"\bascii_uppercase\s*\+\s*(?:string\.)?digits\b", source)):
            duplicates.append(str(path.relative_to(root)))
    assert not duplicates, "Use family_verification.generate_code instead: " + ", ".join(duplicates)
