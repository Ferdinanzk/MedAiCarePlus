"""Family calls (services/family_call.py): the call page and its WebSocket, on the public port and through the
tunnel (scripts/line-webhook/nginx.conf). The link's token is the only key: a page or a socket for an unknown, expired
or malformed token gets 404 (4404), and every route answers 404 while FAMILY_CALL is off. The robot's side of a call is
on the device port (api_device.call)."""

from pathlib import Path
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, WebSocket
from fastapi.responses import FileResponse

from app.services import family_call, live_session

router = APIRouter()

PAGE = Path(__file__).resolve().parent.parent / "family_call_page" / "call.html"
HEADERS = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer", "X-Robots-Tag": "noindex",
           "Permissions-Policy": "microphone=(self), camera=()",
           "Content-Security-Policy": ("default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
                                       "img-src blob:; connect-src 'self'; worker-src blob:; base-uri 'none'; "
                                       "form-action 'none'; frame-ancestors 'none'")}


@router.get("/call/{token}", include_in_schema=False)
async def call_page(token: str):
    if await family_call.open_link(token) is None:
        raise HTTPException(404, "Not Found")
    return FileResponse(PAGE, media_type="text/html", headers=HEADERS)


def _same_origin(websocket: WebSocket) -> bool:
    """The page's own origin only: another site's page that somehow held the token cannot open the call."""
    origin = websocket.headers.get("origin")
    host = websocket.headers.get("host") or ""
    return origin is None or urlsplit(origin).netloc.lower() == host.lower()


@router.websocket("/api/call/{token}/ws")
async def call_socket(websocket: WebSocket, token: str):
    link = await family_call.open_link(token) if _same_origin(websocket) else None
    await websocket.accept()
    if link is None:
        await websocket.close(code=4404)
        return
    await family_call.run_family(live_session.WebSocketRobot(websocket), link)
