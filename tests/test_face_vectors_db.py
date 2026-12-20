"""The two models' face vector tables in a real PostgreSQL (opt-in: RUN_DEMO_DB_TESTS=1 and DATABASE_URL of a throwaway
database with sql/init.sql loaded; never the live one): an installed server has rows of 1024 bytes (Intel's model,
until 19 Dec 2026), gets this version, and may go back to the previous one."""

import asyncio
import os
import re
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

import pytest

from app.services import face_vectors
from tests.test_face_vectors import OLD_STATEMENT

pytestmark = pytest.mark.skipif(os.getenv("RUN_DEMO_DB_TESTS") != "1", reason="isolated PostgreSQL check is opt-in")
REPO = Path(__file__).resolve().parent.parent
INIT_SQL = (REPO / "sql" / "init.sql").read_text(encoding="utf-8")
# What the previous server version asks (its face_vectors.ROWS_SQL and registration)
OLD_ROWS = ('SELECT u.face_label, f.vector FROM face_vector f JOIN "user" u USING (u_id) '
            'WHERE u.user_active = TRUE ORDER BY vector_id')
OLD_INSERT = "INSERT INTO face_vector (u_id, face_label, vector, source) VALUES ($1, $2, $3, 'enroll')"


class Pool:
    def __init__(self, conn):
        self.conn = conn

    @asynccontextmanager
    async def acquire(self):
        yield self.conn


@asynccontextmanager
async def before_the_change():
    """A database as the previous version left it: no arcface_vector, one account with its three old rows. Everything is
    rolled back."""
    import asyncpg
    conn = await asyncpg.connect(os.environ["DATABASE_URL"])
    tx = conn.transaction()
    await tx.start()
    try:
        await conn.execute('DROP TABLE arcface_vector; DELETE FROM "user"')
        label = str(uuid.uuid4())
        u_id = await conn.fetchval('INSERT INTO "user" (name, email, face_label, face_enrolled) '
                                   "VALUES ('Amy', $1, $1, TRUE) RETURNING u_id", label)
        for i in range(3):
            await conn.execute(OLD_INSERT, u_id, label, bytes([i]) * 1024)
        yield conn, u_id, label
    finally:
        await tx.rollback()
        await conn.close()


def test_an_upgraded_database_keeps_the_old_rows_and_asks_for_a_new_registration():
    async def scenario():
        async with before_the_change() as (conn, u_id, label):
            old = await conn.fetch("SELECT * FROM face_vector ORDER BY vector_id")
            for _ in range(2):   # every start runs it
                await conn.execute(INIT_SQL)
            assert await conn.fetch("SELECT * FROM face_vector ORDER BY vector_id") == old
            assert await face_vectors.fetch_rows(conn) == []   # the old numbers are never in the gallery
            assert await face_vectors.status(conn, u_id) == {"enrolled": False, "count": 0, "again": True, "ask": True}
            assert await face_vectors.to_ask(Pool(conn)) == [u_id]
            # Registered again with the new model
            new = face_vectors.to_bytes(range(512))
            await conn.execute("INSERT INTO arcface_vector (u_id, vector, source) VALUES ($1, $2, 'enroll')", u_id, new)
            assert await face_vectors.fetch_rows(conn) == [(label, new)]
            assert await face_vectors.status(conn, u_id) == {"enrolled": True, "count": 1, "again": False, "ask": False}
            assert await face_vectors.to_ask(Pool(conn)) == []
            # Back to the previous version: it makes its own table (there already) and finds everybody as before.
            await conn.execute(OLD_STATEMENT)
            assert [tuple(row) for row in await conn.fetch(OLD_ROWS)] == [(label, bytes([i]) * 1024) for i in range(3)]
            await conn.execute("DELETE FROM face_vector WHERE u_id = $1", u_id)   # it registers somebody again
            await conn.execute(OLD_INSERT, u_id, label, b"x" * 1024)
            # And this version once more: its rows are still there.
            await conn.execute(INIT_SQL)
            assert await face_vectors.fetch_rows(conn) == [(label, new)]
            # Deleting the account deletes the numbers of both models.
            await conn.execute('DELETE FROM "user" WHERE u_id = $1', u_id)
            assert await conn.fetchval("SELECT (SELECT count(*) FROM face_vector) + (SELECT count(*) FROM arcface_vector)") == 0
    asyncio.run(scenario())


@pytest.mark.parametrize("table, size", [("arcface_vector", 1024), ("face_vector", 2048)])
def test_neither_table_takes_the_other_models_numbers(table, size):
    async def scenario():
        import asyncpg
        async with before_the_change() as (conn, u_id, label):
            await conn.execute(INIT_SQL)
            columns, values = ("u_id, face_label", "$1, 'x'") if table == "face_vector" else ("u_id", "$1")
            with pytest.raises(asyncpg.CheckViolationError):
                await conn.execute(f"INSERT INTO {table} ({columns}, vector, source) VALUES ({values}, $2, 'enroll')",
                                   u_id, b"\0" * size)
    asyncio.run(scenario())


def test_an_account_with_a_robot_and_no_face_is_asked_too():
    async def scenario():
        async with before_the_change() as (conn, u_id, label):
            await conn.execute(INIT_SQL)
            await conn.execute('UPDATE "user" SET face_enrolled = FALSE; DELETE FROM face_vector')   # never registered
            assert await face_vectors.to_ask(Pool(conn)) == []
            device = uuid.uuid4()
            await conn.execute("INSERT INTO reachy_device (device_id, u_id, token_hash) VALUES ($1, $2, 'x')", device, u_id)
            assert await face_vectors.status(conn, u_id) == {"enrolled": False, "count": 0, "again": False, "ask": True}
            await conn.execute("UPDATE reachy_device SET revoked_at = NOW() WHERE device_id = $1", device)
            assert await face_vectors.to_ask(Pool(conn)) == []
    asyncio.run(scenario())


def test_an_account_converted_from_photos_is_asked_to_register_again():
    """The photo conversion of 9 Nov 2026 wrote the old rows without setting face_enrolled."""
    async def scenario():
        async with before_the_change() as (conn, u_id, label):
            await conn.execute(INIT_SQL)
            await conn.execute('UPDATE "user" SET face_enrolled = FALSE WHERE u_id = $1', u_id)
            assert await face_vectors.status(conn, u_id) == {"enrolled": False, "count": 0, "again": True, "ask": True}
            assert await face_vectors.to_ask(Pool(conn)) == [u_id]
    asyncio.run(scenario())


@pytest.mark.parametrize("change, count", [
    ("", 1),                                                                # an email, but no password
    ("UPDATE \"user\" SET password_hash = 'x'", 0),                       # email login works
    ("UPDATE \"user\" SET password_hash = 'x', email = NULL", 1),         # no email to log in with
    ("UPDATE \"user\" SET user_active = FALSE", 0),
    ("DELETE FROM face_vector", 0),                                         # face login did not work before either
    ("INSERT INTO arcface_vector (u_id, vector, source) SELECT u_id, decode(repeat('00', 2048), 'hex'), 'enroll' "
     'FROM "user"', 0)])                                                    # registered again
def test_accounts_that_only_their_old_face_can_log_in_are_counted(change, count):
    async def scenario():
        async with before_the_change() as (conn, u_id, label):
            await conn.execute(INIT_SQL)
            await conn.execute(change or "SELECT 1")
            assert await face_vectors.locked_out(Pool(conn)) == count
    asyncio.run(scenario())


def test_the_installer_counts_them_before_the_new_table_exists_and_after():
    """scripts/install.sh asks the running database, which has no arcface_vector before the first install of ArcFace."""
    (stand_in,) = re.findall(r'"(SET search_path.*?;) \$sql;"', (REPO / "scripts" / "install.sh").read_text(encoding="utf-8"))

    async def scenario():
        async with before_the_change() as (conn, u_id, label):
            async def installer_asks():
                await conn.execute("SAVEPOINT asked")
                await conn.execute(stand_in)
                count = await conn.fetchval(face_vectors.LOCKED_OUT_SQL)
                await conn.execute("ROLLBACK TO SAVEPOINT asked")
                return count
            assert await installer_asks() == 1
            await conn.execute(INIT_SQL)
            await conn.execute("INSERT INTO arcface_vector (u_id, vector, source) VALUES ($1, $2, 'enroll')", u_id, b"\0" * 2048)
            assert await installer_asks() == 0   # the real table is read, not the empty stand-in
    asyncio.run(scenario())
