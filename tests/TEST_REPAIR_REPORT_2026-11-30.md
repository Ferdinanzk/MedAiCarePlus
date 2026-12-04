# Tests-only repair ? 30 November 2026

Robot verification: **127 passed in 17.36 seconds**, in one pytest process containing exactly the three requested files. Server tests and PostgreSQL were not run. No application bug was established by this round; the executed failure was a test scenario exceeding the configured rest window.

All edits are under `tests/` directories. Existing uncommitted work was retained. No application edits, staging, commits, deployments, Docker, network, or robot access. The robot's `REST_AFTER_SECONDS = 180.0` and version were left unchanged.

## Changes by file

Paths in the first five rows are relative to `C:/medcareai/MedAiCarePlus`.

| File | Change and retained coverage |
| --- | --- |
| `tests/test_dose_reset.py` | Import `reachy_tasks` and capture `meal_retry_waiting_sql("i")` at collection, alongside the import-time application SQL; assert that shared fragment is present as `meal_retry_waiting`. All reset, transaction, ownership, stock, notification, and refusal assertions remain. The current source already called a builder through `missed_dose_job`; its additional problem was recomputing it after the fixture changed demo mode. See below. |
| `tests/test_reachy_tasks.py` | Update the postponement and cancellation SQL expectations to include the demo-successor exclusion. Preserve the checks on the 20-minute deadline, expiry, queued-only scope, overlap, locking, transaction depth, and resulting task state. Read-query checks already use `reachy_tasks`' shared builders. The two UPDATE statements have no exported SQL builder/constant, so their expectations retain the new predicate explicitly; no app helper was added. |
| `tests/test_wake.py` | Teach `WakeConn.fetchrow` the exact timing-settings SELECT and return 30/10/600 with no saved version. Wake availability and withdrawal assertions are unchanged. Its existing `execute` method already records arbitrary writes, including an applied-version acknowledgement; none of these failing wake requests supplies a version. |
| `tests/test_voice_lines.py` | Replace the literal render count with `len(PATIENT_LINES) * len(LANGUAGES)` and remove the stale eight-line comment. Preserve the exact rendered-text comparison and the no-duplicate-render and no-live-target checks. The two new `not_patient` renders are counted automatically. |
| `tests/conftest.py` (new) | When `RUN_DEMO_DB_TESTS=1` or `RUN_MEDICINE_HANDOFF_DB_TESTS=1`, import real `asyncpg` before test-module collection. This fixes driver selection for `test_robot_timings.py` and the shared demo database harness without changing their assertions, SQL, clocks, or temporary-table isolation. Ordinary non-DB runs retain their existing stubs. Importing the driver does not connect. |

Paths in the next two rows are relative to `C:/medcareai/medcare-reachy-fastcheckin`.

| File | Change and retained coverage |
| --- | --- |
| `medcare_reachy/bridge/tests/test_idle_moves.py` | Derive the long quiet interval and disabled-switch observation interval from the session's current `chat_rest_seconds`. Bound the wait for the next movement by the rest deadline. Give the patient a fresh verified sighting when they begin speaking, so their voice can refresh the rest timer. Preserve multiple idle movements, immediate cancellation on speech, no movement during speech, post-reply delay, resumed movement, and both disabling switches. |
| `medcare_reachy/bridge/tests/test_session_live.py` | Derive simulated live-chat duration from `chat_rest_seconds - 2 * CHECKIN_SILENCE`, replacing the fixed 540 seconds. The live portion still exceeds the 25-second fallback silence limit but leaves room before rest. Preserve the assertions that fallback retains conversation `c7`, remains open after 24 seconds, and ends for silence after another 2 seconds. |

`test_timings.py` and `test_robot_timings.py` were unchanged. The two specified pre-existing server failures (`test_line_kinds.py::test_only_reminder_sends_use_med_reminder` and the `CLAUDE.md` case in `test_live_voice_docs.py`) were left untouched.

## Server order dependence

The concrete collection-time leak is the `asyncpg` module cache:

1. `tests/test_account.py:18?20`, the first alphabetic test module, creates a `ModuleType("asyncpg")`, gives it only `Pool`, and installs it with `sys.modules.setdefault`. Many other unit modules do the same.
2. Application imports then retain that stub, including `app.database.asyncpg`. These are module-level statements, outside monkeypatch teardown.
3. `test_robot_timings.database()` enters `test_demo_medicine_retry.database()`. That harness imports `asyncpg` and calls `asyncpg.connect`. With the stub cached, this fails before temporary tables or route/service assertions run. Every one of the 11 listed timing DB cases shares this path.
4. In the standalone three-module DB run, no earlier unit module installs the stub, so application imports load the real installed driver. This explains the standalone/full-suite discrepancy from the code.

A function-scoped fixture in `test_robot_timings.py` would be too late to prevent application modules from retaining the stub. The new conditional import runs in conftest before collection, so subsequent `setdefault` calls leave the real driver in place. Missing asyncpg remains an error in an explicitly opted-in DB run rather than becoming a skip.

This cause was traced statically, not reproduced against PostgreSQL. The provided full-suite summary did not include those DB tracebacks. A fresh full-suite DB run is still needed to confirm there are no additional failures; this report does not claim those tests now pass.

There was also an import-time configuration mismatch in the dose-reset fake: `dose_reset.DOSES_SQL` is constructed when its module is imported, while `env` later sets `config.REACHY_DEMO_MODE=True`. Recomputing `meal_retry_waiting_sql` inside the fake adds the demo-hold branch even if the original SQL was built with demo mode off. Capturing the expectation from the shared builder at collection keeps the two configurations aligned without patching application SQL. Production demo configuration is read at process startup; this test-fixture mismatch does not establish a production defect.

## Verification and limits

Final command, from the robot repository, with `PYTHONDONTWRITEBYTECODE=1` to avoid app bytecode writes:

```text
C:/Users/you/anaconda3/python.exe -m pytest -q -p no:cacheprovider --basetemp=C:/medcareai/notes/2026-11-30-demo-retry/pt-repair medcare_reachy/bridge/tests/test_idle_moves.py medcare_reachy/bridge/tests/test_session_live.py medcare_reachy/bridge/tests/test_timings.py
```

Result: **127 passed in 17.36 seconds**. The initial run was **126 passed, 1 failed**: the idle test continued simulating speech without a recent patient sighting and crossed the 180-second rest deadline. The verified sighting at speech onset corrected that stimulus. The final run above included all three files together again.

All seven changed Python files passed AST parsing. Git whitespace checks passed for the modified tracked test files with existing CRLF endings accepted. SHA-256 comparisons against the pre-edit snapshot found changes only in the six existing test files listed above; tracked non-test files and the captured untracked server service files were unchanged. New files are this report and `tests/conftest.py`.

No server suite, database suite, or extra robot test file was executed. Server repairs remain statically reviewed and await the requested container/database rerun. No new real application bug was found; the two pre-existing server failures remain outside this repair.
