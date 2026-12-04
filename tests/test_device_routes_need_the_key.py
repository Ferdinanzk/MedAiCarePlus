"""Every route under /api/device/ asks for the robot's key. Since 15 Nov 2026 the tunnel's proxy has a door for the
device API (scripts/line-webhook/nginx.conf, port 8082), so a route written without the key check would be open to
the internet. This walks the app's routes; a new device route without the check fails here."""

import inspect
import sys
import types

_asyncpg_stub = types.ModuleType("asyncpg")
_asyncpg_stub.Pool = object
sys.modules.setdefault("asyncpg", _asyncpg_stub)

from fastapi.routing import APIRoute
from starlette.routing import WebSocketRoute

from app.main import app
from app.services.device_auth import get_device, get_device_for_heartbeat

KEY_CHECKS = {get_device, get_device_for_heartbeat}


def _calls(dependant) -> set:
    found = {dependant.call}
    for sub in dependant.dependencies:
        found |= _calls(sub)
    return found


def _device_routes(kind):
    """The app's own device routes (another test file adds probe routes of its own to the same app)."""
    return [route for route in app.routes
            if isinstance(route, kind) and route.path.startswith("/api/device/")
            and route.endpoint.__module__.startswith("app.")]


def test_every_device_http_route_checks_the_robot_key():
    routes = _device_routes(APIRoute)
    assert len(routes) >= 21                                   # the routes of api_device.py: the walk found them
    without = [f"{sorted(route.methods)} {route.path}" for route in routes
               if not KEY_CHECKS & _calls(route.dependant)]
    assert without == []


def test_every_device_websocket_checks_the_robot_key_before_anything_else():
    routes = _device_routes(WebSocketRoute)
    assert [route.path for route in routes] == ["/api/device/conversations/live", "/api/device/call"]   # + family call
    for route in routes:
        source = inspect.getsource(route.endpoint)
        check = source.index("await get_device_ws(websocket)")
        for later in ("websocket.accept(", "websocket.receive", "_live_chats"):
            assert later not in source[:check], f"{route.path}: {later} before the key check"
