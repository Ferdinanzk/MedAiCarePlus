"""Load the real driver before collection when PostgreSQL tests are opted in."""

import os


# Many unit modules install a Pool-only asyncpg stub with sys.modules.setdefault
# at import time. An ordinary fixture is too late: app.database would already
# retain that stub, and the DB harness's asyncpg.connect would not exist.
# Importing the driver opens no connection. Missing dependencies should fail an
# explicitly requested DB run rather than silently skip its integration tests.
if any(os.getenv(flag) == "1" for flag in ("RUN_DEMO_DB_TESTS", "RUN_MEDICINE_HANDOFF_DB_TESTS")):
    import asyncpg  # noqa: F401
