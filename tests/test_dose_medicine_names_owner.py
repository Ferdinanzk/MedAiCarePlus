"""Dose-name query compatibility and single ownership (including a duplicate probe)."""

import ast
import asyncio
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from app.services.dose_medicine import dose_medicine_names


QUERY = (
    "SELECT m.med_name FROM intake i JOIN medication m ON m.med_id = i.med_id "
    "WHERE i.u_id = $1 AND i.intk_id = ANY($2::int[]) ORDER BY i.intk_id"
)
OWNER = "services/dose_medicine.py"
APP = Path(__file__).resolve().parents[1] / "app"


@pytest.mark.parametrize("ids,rows,expected", [
    ([101, 102], [{"med_name": "Metformin"}, {"med_name": "Aspirin"}], "Metformin\u3001Aspirin"),
    ([], [], ""),
    ([999], [], ""),
    # Database order wins over request order and alphabetical medicine-name order.
    ([102, 101], [{"med_name": "Metformin"}, {"med_name": "Aspirin"}], "Metformin\u3001Aspirin"),
])
def test_dose_medicine_names(ids, rows, expected):
    conn = AsyncMock()
    conn.fetch.return_value = rows
    assert asyncio.run(dose_medicine_names(conn, 7, tuple(ids))) == expected
    # Pin ORDER BY, user scoping and list conversion, as well as the returned text.
    conn.fetch.assert_awaited_once_with(QUERY, 7, ids)


def _query_owners(sources):
    owners = []
    for name, source in sources:
        for node in ast.walk(ast.parse(source, filename=name)):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                if " ".join(node.value.split()) == QUERY:
                    owners.append(name)
    return owners


def _assert_one_owner(sources):
    owners = _query_owners(sources)
    assert owners == [OWNER], f"Use dose_medicine.dose_medicine_names: {owners}"


def test_dose_medicine_names_has_one_owner():
    _assert_one_owner([
        (p.relative_to(APP).as_posix(), p.read_text(encoding="utf-8-sig"))
        for p in sorted(APP.rglob("*.py"))
    ])


def test_owner_guard_rejects_duplicate_query():
    # In-memory probe: never put a duplicate into application files.
    source = (APP / OWNER).read_text(encoding="utf-8-sig")
    with pytest.raises(AssertionError, match="duplicate.py"):
        _assert_one_owner([(OWNER, source), ("services/duplicate.py", source)])
