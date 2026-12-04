"""30 Nov 2026 timings: validation plus real SQL over isolated PostgreSQL TEMP tables.

DB cases require RUN_DEMO_DB_TESTS=1 and the updated sql/init.sql schema, as the demo retry tests do.
HTTP uses ASGI transport in-process; LINE, device control and background services cannot send anything.
"""
import asyncio
import json
import os
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.dependencies import get_consented_user
from app.routers import api_device, api_notify
from app.services import demo_medicine as demo
from app.services import reachy_tasks, robot_timings
from app.services.device_auth import get_device_for_heartbeat
from tests import test_demo_medicine_retry as retry

DB = pytest.mark.skipif(os.getenv("RUN_DEMO_DB_TESTS") != "1", reason="isolated PostgreSQL check is opt-in")
BODY = {"remind_before_minutes": 5, "remind_after_minutes": 10, "remind_after_retries": 3,
        "notify_family_on_missed": True, "notify_family_on_bad_mood": True}


def application():
    app = FastAPI()
    app.include_router(api_notify.router)
    app.include_router(api_device.router)
    app.dependency_overrides[get_consented_user] = lambda: {"u_id": 1}
    app.dependency_overrides[get_device_for_heartbeat] = lambda: {
        "u_id": 1, "device_id": retry.DEVICE, "revoked": False, "consent_current": True}
    return app


@pytest.mark.parametrize("key,bad", [
    ("medicine_search_seconds", 9), ("medicine_search_seconds", 301),
    ("medicine_retry_seconds", 4), ("medicine_retry_seconds", 601),
    ("chat_rest_seconds", 29), ("chat_rest_seconds", 3601),
    ("medicine_search_seconds", True), ("medicine_retry_seconds", "10"),
    ("chat_rest_seconds", 180.5),
])
@pytest.mark.parametrize("method", ["post", "put"])
def test_settings_route_rejects_invalid_timings_before_writing(key, bad, method):
    with TestClient(application()) as client, patch.object(api_notify, "get_pool") as pool:
        response = getattr(client, method)("/api/notify/settings", json={**BODY, key: bad})
    assert response.status_code == 422
    pool.assert_not_called()


@pytest.mark.parametrize("seconds,expected", [(10, (5, 8)), (30, (16, 25)), (31, (17, 26)),
                                              (60, (32, 50)), (300, (160, 250))])
def test_scaled_stages(seconds, expected):
    assert demo.search_stages(seconds) == expected


def test_every_allowed_search_has_separate_stages_before_end():
    for seconds in range(10, 301):
        patient, family = demo.search_stages(seconds)
        assert 1 <= patient < family < seconds


@asynccontextmanager
async def database():
    async with retry.database() as (conn, _):
        # LIKE deliberately omits defaults in the shared isolation harness; set only this route's defaults.
        await conn.execute("CREATE UNIQUE INDEX timing_settings_user ON notification_settings(u_id)")
        await conn.execute("ALTER TABLE notification_settings "
                           "ALTER COLUMN medicine_search_seconds SET DEFAULT 30, "
                           "ALTER COLUMN medicine_retry_seconds SET DEFAULT 10, "
                           "ALTER COLUMN chat_rest_seconds SET DEFAULT 600, "
                           "ALTER COLUMN updated_at SET DEFAULT NOW(), "
                           "ALTER COLUMN remind_before_minutes SET DEFAULT 5, "
                           "ALTER COLUMN remind_after_minutes SET DEFAULT 10, "
                           "ALTER COLUMN remind_after_retries SET DEFAULT 3, "
                           "ALTER COLUMN notify_family_on_missed SET DEFAULT TRUE, "
                           "ALTER COLUMN notify_family_on_bad_mood SET DEFAULT TRUE, "
                           "ALTER COLUMN notify_family_on_taken SET DEFAULT TRUE, "
                           "ALTER COLUMN overdose_protection SET DEFAULT TRUE")

        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return conn.now

        pool = retry.Pool(conn)
        with patch.object(api_notify, "get_pool", return_value=pool), \
                patch.object(api_device, "get_pool", return_value=pool), \
                patch.object(robot_timings, "datetime", Clock), \
                patch.object(reachy_tasks, "extend_leases", AsyncMock()), \
                patch.object(reachy_tasks, "extend_for_companion", AsyncMock()), \
                patch.object(reachy_tasks, "task_due", AsyncMock(return_value=False)), \
                patch.object(reachy_tasks, "companion_chat", return_value=None), \
                patch.object(api_device.consent_service, "get_state", AsyncMock(return_value={})), \
                patch.object(api_device.robot_control, "from_heartbeat", return_value=None):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=application()),
                                         base_url="http://test") as client:
                yield conn, client


@DB
def test_settings_defaults_and_older_dashboard_preserves_saved_timings():
    async def scenario():
        async with database() as (conn, client):
            await conn.execute("DELETE FROM notification_settings")
            data = (await client.get("/api/notify/settings")).json()
            assert {key: data[key] for key in robot_timings.DEFAULTS} == robot_timings.DEFAULTS
            assert data["version"] and data["overdose_protection"] is True
            assert data["timing_status"]["state"] == "pending"
            response = await client.put("/api/notify/settings", json={**BODY, "medicine_search_seconds": 90,
                                        "medicine_retry_seconds": 40, "chat_rest_seconds": 180})
            assert response.status_code == 200
            saved = (await client.get("/api/notify/settings")).json()
            assert saved["version"] != data["version"]
            await client.post("/api/notify/settings", json={**BODY, "remind_before_minutes": 8})
            kept = (await client.get("/api/notify/settings")).json()
            assert [kept[key] for key in robot_timings.DEFAULTS] == [90, 40, 180]
            assert kept["version"] == saved["version"]
            assert kept["remind_before_minutes"] == 8
            assert await conn.fetchval("SELECT count(*) FROM notification_settings WHERE u_id=2") == 0
    asyncio.run(scenario())


@DB
@pytest.mark.parametrize("search,wait,rest", [(10, 5, 30), (300, 600, 3600)])
def test_settings_accept_range_endpoints(search, wait, rest):
    async def scenario():
        async with database() as (_, client):
            assert (await client.post("/api/notify/settings", json={**BODY, "medicine_search_seconds": search,
                "medicine_retry_seconds": wait, "chat_rest_seconds": rest})).status_code == 200
            data = (await client.get("/api/notify/settings")).json()
            assert [data[key] for key in robot_timings.DEFAULTS] == [search, wait, rest]
    asyncio.run(scenario())


@DB
def test_heartbeat_defaults_acknowledgement_and_stable_applied_time_are_per_device():
    async def scenario():
        async with database() as (conn, client):
            await conn.execute("DELETE FROM notification_settings")
            first = (await client.post("/api/device/heartbeat", json={"bridge_version": "0.18.23"})).json()
            timings = first["timing_settings"]
            assert {key: timings[key] for key in robot_timings.DEFAULTS} == robot_timings.DEFAULTS
            assert timings["version"] == conn.now.isoformat()
            device = await conn.fetchrow("SELECT * FROM reachy_device")
            assert device["applied_timing_version"] is None
            conn.now += timedelta(seconds=40)
            assert (await client.get("/api/notify/settings")).json()["timing_status"]["state"] == "unconfirmed"
            payload = {"timings_applied_version": timings["version"]}
            assert (await client.post("/api/device/heartbeat", json=payload)).status_code == 200
            status = (await client.get("/api/notify/settings")).json()["timing_status"]
            assert status == {"state": "using", "applied_at": conn.now.isoformat()}
            conn.now += timedelta(seconds=10)
            await client.post("/api/device/heartbeat", json=payload)
            assert (await client.get("/api/notify/settings")).json()["timing_status"] == status
            # Missing/stale reports never prove the current settings were applied.
            for report in ({}, {"timings_applied_version": "another-patient-version"}):
                await client.post("/api/device/heartbeat", json=report)
                assert (await client.get("/api/notify/settings")).json()["timing_status"]["state"] == "unconfirmed"
                expected = report.get("timings_applied_version", timings["version"])
                assert await conn.fetchval("SELECT applied_timing_version FROM reachy_device") == expected
            await client.post("/api/notify/settings", json={**BODY, "chat_rest_seconds": 180})
            await client.post("/api/device/heartbeat", json=payload)
            assert (await client.get("/api/notify/settings")).json()["timing_status"]["state"] != "using"
    asyncio.run(scenario())


@DB
def test_heartbeat_uses_paired_patient_and_does_not_confirm_another_patient_version():
    async def scenario():
        async with database() as (conn, client):
            await conn.execute("UPDATE notification_settings SET medicine_search_seconds=60, "
                               "medicine_retry_seconds=25, chat_rest_seconds=180, updated_at=$1", conn.now)
            other = conn.now + timedelta(seconds=1)
            await conn.execute("INSERT INTO notification_settings(u_id, chat_rest_seconds, updated_at) "
                               "VALUES(2, 900, $1)", other)
            body = (await client.post("/api/device/heartbeat", json={"timings_applied_version": other.isoformat()})).json()
            assert body["timing_settings"] == {"medicine_search_seconds": 60, "medicine_retry_seconds": 25,
                                                "chat_rest_seconds": 180, "version": conn.now.isoformat()}
            assert await conn.fetchval("SELECT applied_timing_version FROM reachy_device") == other.isoformat()
            assert (await client.get("/api/notify/settings")).json()["timing_status"]["state"] != "using"
    asyncio.run(scenario())


@DB
@pytest.mark.parametrize("seconds", [10, 30, 60, 300])
def test_visit_captures_settings_at_search_start_and_scales_stages(seconds):
    async def scenario():
        async with database() as (conn, _):
            await conn.execute("UPDATE notification_settings SET medicine_search_seconds=$1, "
                               "medicine_retry_seconds=17, remind_after_retries=0", seconds)
            tid = await retry.start(conn)
            task = await retry.row(conn, tid)
            assert demo.detail(task)["demo_search"]["search_seconds"] == seconds
            await conn.execute("UPDATE notification_settings SET medicine_search_seconds=200")
            patient, family = demo.search_stages(seconds)
            for elapsed in (patient, family, seconds - .01):
                conn.now = retry.T0 + timedelta(seconds=elapsed)
                await demo.sweep(conn.now)
                assert (await retry.row(conn, tid))["status"] == "searching"
            keys = [r["dedupe_key"] for r in await conn.fetch("SELECT dedupe_key FROM notification_outbox")]
            assert {int(k.split(":")[2]) for k in keys} == {0, 16, 25}  # stable stage IDs, scaled delivery times
            payload = await reachy_tasks.task_payload(conn, await retry.row(conn, tid))
            assert payload["search_seconds"] == seconds
            assert payload["search_elapsed_seconds"] == pytest.approx(seconds - .01)
            conn.now = retry.T0 + timedelta(seconds=seconds)
            await demo.sweep(conn.now)
            assert (await retry.row(conn, tid))["status"] == "not_found"
            assert await retry.dose_status(conn) == "skipped"
    asyncio.run(scenario())


@DB
def test_queued_visit_reads_new_settings_only_when_search_starts():
    async def scenario():
        async with database() as (conn, _):
            async with conn.transaction():
                tid = await reachy_tasks.enqueue_reachy_task(conn, 1, retry.T0, [101], "manual",
                                                            conn.now + timedelta(minutes=15), at=conn.now)
            leased = await reachy_tasks._lease_once(1, retry.DEVICE)
            assert "search_seconds" not in leased
            await conn.execute("UPDATE notification_settings SET medicine_search_seconds=120")
            payload = await reachy_tasks.set_status(1, retry.DEVICE, tid, "searching", {})
            assert payload["search_seconds"] == 120
            await conn.execute("UPDATE notification_settings SET medicine_search_seconds=10")
            repeated = await reachy_tasks.set_status(1, retry.DEVICE, tid, "searching", {})
            assert repeated["search_seconds"] == 120
            assert repeated["demo_search"]["started_at"] == payload["demo_search"]["started_at"]
    asyncio.run(scenario())


@DB
def test_retry_wait_and_round_limit_are_frozen_but_next_search_uses_new_duration():
    async def scenario():
        async with database() as (conn, _):
            await conn.execute("UPDATE notification_settings SET medicine_search_seconds=10, "
                               "medicine_retry_seconds=17, remind_after_retries=2")
            first = await retry.start(conn)
            await conn.execute("UPDATE notification_settings SET medicine_search_seconds=60, "
                               "medicine_retry_seconds=5, remind_after_retries=0")
            conn.now += timedelta(seconds=10)
            await demo.sweep(conn.now)
            successor, = await retry.queued(conn)
            assert successor["not_before"] == conn.now + timedelta(seconds=17)
            assert demo.detail(successor)["demo_search"]["demo_rounds"] == 3
            assert demo.detail(successor)["demo_search"]["retry_seconds"] == 17
            conn.now = successor["not_before"] - timedelta(microseconds=1)
            assert await reachy_tasks._lease_once(1, retry.DEVICE) is None
            conn.now = successor["not_before"]
            next_task = await reachy_tasks._lease_once(1, retry.DEVICE)
            second = await reachy_tasks.set_status(1, retry.DEVICE, next_task["task_id"], "searching", {})
            assert second["search_seconds"] == 60
            assert second["demo_search"]["retry_seconds"] == 17
            assert second["demo_search"]["demo_rounds"] == 3
            assert demo.detail(await retry.row(conn, first))["demo_search"]["search_seconds"] == 10
            conn.now += timedelta(seconds=60)
            await demo.sweep(conn.now)
            third, = await retry.queued(conn)
            assert third["not_before"] == conn.now + timedelta(seconds=17)
    asyncio.run(scenario())
