"""Run the app on two listeners that share one process, one lifespan and one monitor registry.

:8000 is public (browser, LINE webhook through the tunnel). :8001 is the robot
device API, reachable only on the compose network; app/main.py rejects device
routes and device tokens on the public port.
"""

import asyncio
import contextlib
import logging
import os
import sys

import uvicorn

from app import config, startup_report
from app.config import DEVICE_PORT, PUBLIC_PORT
from app.main import app, mark_models, start_faces
from app.services import arcface_file
from app.services.face_recognition_service import FaceRecognitionService

log = logging.getLogger("app.startup")
FIRST_WAIT_SECONDS, LONGEST_WAIT_SECONDS = 60, 3600   # between two tries to get the face model, twice as long each time


async def get_face_model() -> None:
    """An image without the ArcFace file (config.ARCFACE_MODEL_PATH): get it, then recognise people without a restart.
    It starts once the server answers, so the start and the health check never wait for a download, and only here: a
    test, a tool or scripts/install.sh does not run this program, so none of them ever downloads anything."""
    if FaceRecognitionService._available or config.ARCFACE_MODEL_PATH.is_file():
        return
    meanwhile = "nobody is recognised until it is here (face login, medicine visits, the Intake page)"
    wait = FIRST_WAIT_SECONDS
    while True:
        startup_report.mark("faces", False, f"downloading the ArcFace model: {meanwhile}", pending=True)
        try:
            await asyncio.to_thread(arcface_file.fetch, config.ARCFACE_MODEL_PATH)
            break
        except Exception as error:   # no internet, a broken download, a full disk: the server goes on without it
            startup_report.mark("faces", False, f"the ArcFace model could not be downloaded ({type(error).__name__}: "
                                                f"{error}), next try in {wait // 60} min: {meanwhile}", pending=True)
        await asyncio.sleep(wait)
        wait = min(2 * wait, LONGEST_WAIT_SECONDS)
    await asyncio.to_thread(FaceRecognitionService.get_instance().load)
    await start_faces()
    await mark_models()


async def main() -> None:
    public = uvicorn.Server(uvicorn.Config(app, host="0.0.0.0", port=PUBLIC_PORT, lifespan="on"))
    device = uvicorn.Server(uvicorn.Config(app, host="0.0.0.0", port=DEVICE_PORT, lifespan="off"))
    # Signal handling belongs to the public server (it owns the lifespan); the
    # device server must not replace its SIGTERM/SIGINT handlers.
    setattr(device, "capture_signals", contextlib.nullcontext)
    public_task = asyncio.create_task(public.serve())
    while not public.started and not public_task.done():
        await asyncio.sleep(.05)
    if public_task.done() and not public.started:
        # The lifespan failed (uvicorn logs "Application startup failed"): say so, and exit non-zero so the container's
        # restart policy and `docker ps` show a failure instead of a clean exit with no device port
        log.error("[STARTUP] FAILED: the application did not start (see the error above); exiting")
        await public_task
        return 1
    device_task = asyncio.create_task(device.serve())
    log.info("[STARTUP] device_api: OK listening on 0.0.0.0:%d in the container; the host maps DEVICE_BIND=%s:%d to it "
             "(scripts/medcare-boot.ps1 checks that the host port is really bound)", DEVICE_PORT,
             os.getenv("DEVICE_BIND", "127.0.0.1"), DEVICE_PORT)
    face_model = asyncio.create_task(get_face_model(), name="face-model")
    await public_task
    device.should_exit = True
    face_model.cancel()
    await device_task
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
