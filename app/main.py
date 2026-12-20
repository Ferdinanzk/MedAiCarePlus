from contextlib import asynccontextmanager
import asyncio
import logging
import os
from fastapi import FastAPI
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from starlette.datastructures import Headers

from app import config, startup_report
from app.database import init_pool, close_pool
from app.config import FRONTEND_URL
from app.services.face_recognition_service import FaceRecognitionService
from app.services.emotion_service import EmotionService
from app.services.ocr_service import OCRService
from app.services.line_service import LineService
from app.services.intake_detection import IntakeDetectionService
from app.services.landmark_service import LandmarkService
from app.services.liveness_service import LivenessService
from app.routers import auth, emotion, ocr, medicines, notifications, display
from app.routers import api_face, api_ocr as api_ocr_router, api_emotion as api_emotion_router, api_notify, api_auth, api_family, api_medications, api_history, api_intake, api_monitor
from app.routers import api_legal, api_consent, api_account, api_reachy, api_device, api_conversations, api_memory
from app.routers import api_ai, api_dose_video, api_line_admin, api_line_drafts, api_live_admin, family_call as family_call_router
from app.routers.api_notify import line_router
from app.jobs.scheduler import start_scheduler, stop_scheduler
from app.database import get_pool
from app.services.legal_service import register_documents
from app.services import ai_settings, ai_store, face_vectors, line_pause, line_photo, reminders, live_reply_hold
from app.startup_checks import run_startup_checks, check_ai_settings, check_restore_state
from app.config import DEVICE_PORT
from app.services.outbox_dispatcher import start_dispatcher, stop_dispatcher
from app.services.schedule import DoseRefused

# Nothing else configures logging, and Python drops INFO by default: the server's own INFO lines (robot identity
# checks, the .env key fill) never reached `docker compose logs`. Give the root logger a handler and let "app.*" log INFO.
logging.basicConfig(format="%(levelname)s:%(name)s:%(message)s")
logging.getLogger("app").setLevel(logging.INFO)

log = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Each stage logs one [STARTUP] line with the real reason when it fails (app/startup_report.py); GET /health
    # carries the same report for scripts/medcare-boot.ps1, the host's boot script
    startup_report.begin()
    problems = run_startup_checks()
    startup_report.mark("environment", True, startup_report.environment(problems))
    try:
        attempt = await init_pool()   # retried: postgres may still be starting after a reboot
    except Exception as error:
        startup_report.mark("database", False, f"{type(error).__name__}: {error}")
        raise
    startup_report.mark("database", True, f"postgres answered on attempt {attempt}; sql/init.sql applied")
    async with get_pool().acquire() as conn:
        await check_restore_state(conn)
        await ai_store.seed_from_env(conn)   # first start only; checks .env (check_ai_settings) before copying it
        await ai_store.fill_openrouter_keys_from_env(config.OPENROUTER_API_KEY)   # every start: keyless ones only
        ai_settings.set_current(await ai_store.load(conn))
        await line_pause.load(conn)
        await live_reply_hold.load(conn)
        try:   # LINE photo reads a restart or a shutdown cut off: marked failed and answered (never stops the start)
            await line_photo.sweep_stale(conn)
        except Exception as error:
            log.warning("[LINE] photo: the start-up sweep failed (%s)", type(error).__name__)
        unusable = []
        for job in ai_settings.JOBS:   # before check_ai_settings, which can stop a prod start
            if not ai_settings.job_usable(ai_settings.current(), job):
                unusable.append(job)
                log.warning("AI job %s has no usable model (a tested model whose connection has a key that can be "
                            "read), so it can't run; choose one on the Settings page's AI connections card", job)
        startup_report.mark("ai_settings", not unusable, startup_report.ai_jobs(ai_settings.current(), unusable),
                            warn=True)
        live_status, live_detail = startup_report.gpt_live(ai_settings.current())
        startup_report.mark("gpt_live", live_status == "ok", live_detail,
                            pending=live_status in ("no_check", "check_failed"), warn=True)
        check_ai_settings(ai_settings.current())
        await register_documents(conn)   # after the AI settings: the notices name the services in use
    FaceRecognitionService.get_instance()
    await start_faces()
    EmotionService.get_instance()
    OCRService.get_instance()
    LineService.get_instance()
    IntakeDetectionService.get_instance()
    LandmarkService.get_instance()
    await mark_models()
    liveness = LivenessService.get_instance()
    liveness.warm_up()
    startup_report.mark("liveness", *startup_report.liveness(liveness), warn=True)
    start_scheduler()
    from app.jobs.scheduler import scheduler
    jobs = [job.id for job in scheduler.get_jobs()]
    startup_report.mark("scheduler", bool(jobs), f"{len(jobs)} jobs: {', '.join(jobs)}")
    await start_dispatcher()
    startup_report.mark("outbox", True, "dispatcher started (rows left in 'sending' are re-queued)")
    line_ready = bool(getattr(LineService, "_available", False))
    startup_report.mark("line", line_ready,
                        "channel token set" if line_ready else
                        "LINE_CHANNEL_ACCESS_TOKEN is empty: no LINE messages go out", warn=True)
    counts = await reminders.reload()   # pending reminders a previous process left: armed again (services/reminders.py)
    startup_report.mark("reminders", counts is not None,
                        (f"{counts['armed']} pending re-armed, {counts['expired']} expired (over "
                         f"{reminders.LATE_FIRE_SECONDS // 60} min late), {counts['undelivered']} given up"
                         if counts else "the start-up sweep failed (see the traceback above)"))
    startup_report.finish_in_background(ai_settings.current(), live_status=live_status)
    from app.services import demo_medicine
    demo_medicine.start()
    yield
    from app.services import live_web_end
    await live_web_end.settle()   # the last words of a chat ended a moment ago are still being checked
    await demo_medicine.stop()
    await stop_dispatcher()
    stop_scheduler()
    await close_pool()


async def start_faces() -> None:
    """The gallery from the stored face vectors and the `faces` stage: at the start, and again when a missing model file
    has come (app/serve.py)."""
    try:   # face login's gallery: the arcface_vector rows (never photos); counts only, no labels
        labels = await face_vectors.reload()
        log.info("[FaceRecognition] gallery loaded from the face vectors: %d label(s)", labels)
    except Exception as error:
        log.warning("[FaceRecognition] the face vectors were not loaded (%s): the gallery is empty",
                    type(error).__name__)
        FaceRecognitionService.problem = "the stored face vectors could not be read"   # the start-up stage says it
    try:
        unconverted = await face_vectors.photos_without_vectors()
        if unconverted:
            log.warning("[FaceRecognition] %d face photo(s) in the photo folder have no face vectors (not converted "
                        "yet, or skipped by the conversion), so face login, the robot and the intake monitor do not "
                        "recognise them", unconverted)
    except Exception as error:
        log.warning("[FaceRecognition] the photo folder check failed (%s)", type(error).__name__)
    try:
        to_ask, locked_out = await face_vectors.to_ask(), await face_vectors.locked_out()
    except Exception as error:
        to_ask, locked_out = None, 0
        log.warning("[FaceRecognition] who must register a face could not be read (%s)", type(error).__name__)
    if to_ask:
        log.warning("[FaceRecognition] account(s) %s have no usable face vector: 小慈 cannot find them at medicine time "
                    "and face login does not know them until they register their face in the app",
                    ", ".join(map(str, to_ask)))
    startup_report.mark("faces", *startup_report.faces(FaceRecognitionService, to_ask, locked_out),
                        warn=getattr(FaceRecognitionService, "problem", None) is None)


async def mark_models() -> None:
    """The `models` stage: what is loaded now. Called when start_faces is."""
    models = {name: bool(getattr(service, "_available", False)) for name, service in (
        ("face_recognition", FaceRecognitionService), ("emotion", EmotionService), ("ocr", OCRService),
        ("intake_detection", IntakeDetectionService), ("landmarks", LandmarkService))}
    # The speech-emotion model (services/voice_emotion.py) is optional: loaded now so the first utterance does not
    # wait for it, reported on the same line, and never what makes this stage fail
    from app.services.voice_emotion import VoiceEmotionModel
    voice = await asyncio.get_running_loop().run_in_executor(None, VoiceEmotionModel.get)
    # The attention gate's listener (services/side_talk.py: name spotter, SenseVoice) is optional too, and only for
    # live chats, family calls (which hear the patient's answer with it) and the wake call's name check (services/
    # wake.py, with LIVE_VOICE_TEST whatever LIVE_ATTENTION says): loaded now so none waits for it, and the heartbeat's
    # wake_call (wake.models_ready) is true from the start
    attention_models = "off"
    if config.LIVE_VOICE_TEST or config.FAMILY_CALL:
        from app.services.side_talk import Models as AttentionModels
        loaded = await asyncio.get_running_loop().run_in_executor(None, AttentionModels.get)
        attention_models = "ok" if loaded.names and loaded.words else ("partial" if loaded.names or loaded.words
                                                                       else "missing")
    startup_report.mark("models", all(models.values()),
                        ", ".join(f"{name} {'ok' if ok else 'MISSING'}" for name, ok in models.items())
                        + f", voice_emotion {'ok' if voice.available else 'off'}"
                        + f", attention {attention_models}", warn=True)


app = FastAPI(title="MedAiCarePlus", version="1.0.0", lifespan=lifespan)


@app.exception_handler(DoseRefused)
async def dose_refused(request, exc: DoseRefused):
    """Every route (both ports) refuses a dose overdose protection stops the same way: 409 with the reason
    (dose_not_due_yet, dose_too_soon, daily_max_reached, dose_expired), its times and the patient's sentence. On the
    device port the sentence also comes as a `clip` in the live voice (services/speech_clips.py): its spoken form in
    Traditional, issued to the refused dose's patient, who is the device's own."""
    body = exc.body()
    if request.url.path.startswith("/api/device/") and exc.u_id is not None:
        from app.services import dose_safety, speech_clips

        clip = speech_clips.issue(exc.u_id, dose_safety.reply_text(exc, body["language"], spoken=True),
                                  body["language"])
        if clip is not None:
            body["clip"] = clip
    return JSONResponse(body, status_code=409)


@app.exception_handler(RequestValidationError)
async def invalid_request(request, exc: RequestValidationError):
    """FastAPI's 422 copies the request input back. On the AI card that input holds a plain API key, so the card
    answers a bare code. A device route answers without the input: a robot's NaN or Infinity cannot be written back
    as JSON, and the default answer then failed with a 500. Every other route keeps the default answer."""
    if request.url.path.startswith("/api/ai/"):
        return JSONResponse({"detail": "invalid_request"}, status_code=422)
    if request.url.path.startswith("/api/device/"):
        errors = [{key: value for key, value in error.items() if key != "input"} for error in exc.errors()]
        return JSONResponse({"detail": jsonable_encoder(errors)}, status_code=422)
    return await request_validation_exception_handler(request, exc)


class DevicePortIsolation:
    """Device routes exist only on the private port; device tokens never work on the public one.

    A plain ASGI middleware, so the rule covers WebSockets too: an @app.middleware("http") never sees them (spec
    2026-10-12-live-voice-2a-design.md A2, flaw F22). HTTP: 404 on the wrong port, then 401 for a device token on the
    public port, as before. A WebSocket on the wrong port, or with a device token on the public port, is closed with
    1008 before its handshake completes (uvicorn answers it with HTTP 403). scope["path"] is the path the router
    matches."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        server = scope.get("server")
        on_device_port = bool(server) and server[1] == DEVICE_PORT
        wrong_port = scope["path"].startswith("/api/device/") != on_device_port
        device_token = (not on_device_port
                        and Headers(scope=scope).get("authorization", "").lower().startswith("bearer rdv1."))
        if scope["type"] == "websocket" and (wrong_port or device_token):
            await send({"type": "websocket.close", "code": 1008})
            return
        if wrong_port:
            await JSONResponse({"detail": "Not Found"}, status_code=404)(scope, receive, send)
            return
        if device_token:
            await JSONResponse({"detail": "Invalid or expired token"}, status_code=401)(scope, receive, send)
            return
        await self.app(scope, receive, send)


app.add_middleware(DevicePortIsolation)   # where the http-only rule was, so CORS still runs outside it

# CORS for React frontend (local dev + Vercel production)
_cors_origins = [FRONTEND_URL, "http://localhost:5173", "http://localhost:3000"]
# Auto-detect Vercel production URLs
_vercel_url = os.getenv("VERCEL_URL")
if _vercel_url:
    _cors_origins.append(f"https://{_vercel_url}")
# Also allow any medaicareplus vercel subdomain
if "medaicareplus" in FRONTEND_URL:
    _cors_origins.append(FRONTEND_URL)

app.add_middleware(
    CORSMiddleware,
    allow_origins=list(set(_cors_origins)),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Legacy static assets (CSS, JS for Jinja2 templates)
app.mount("/static", StaticFiles(directory="static"), name="static")

# ── Legacy HTML routes (Jinja2 templates) ──────────────────────────────────────
app.include_router(auth.router,          prefix="/auth",          tags=["auth"])
app.include_router(emotion.router,       prefix="/emotion",       tags=["emotion"])
app.include_router(ocr.router,           prefix="/ocr",           tags=["ocr"])
app.include_router(medicines.router,     prefix="/medicines",     tags=["medicines"])
app.include_router(notifications.router, prefix="/notifications", tags=["notifications"])
app.include_router(display.router,       prefix="/display",       tags=["display"])

# ── New JSON API routes for React frontend ───────────────────────────────────
app.include_router(api_face.router,          tags=["api-face"])
app.include_router(api_ocr_router.router,    tags=["api-ocr"])
app.include_router(api_emotion_router.router, tags=["api-emotion"])
app.include_router(api_notify.router,       tags=["api-notify"])
app.include_router(api_auth.router,          tags=["api-auth"])
app.include_router(api_family.router,        tags=["api-family"])
app.include_router(api_medications.router,   tags=["api-medications"])
app.include_router(api_history.router,       tags=["api-history"])
app.include_router(api_intake.router,        tags=["api-intake"])
app.include_router(api_monitor.router,       tags=["intake-monitor"])
app.include_router(line_router,              tags=["line-webhook"])
app.include_router(api_legal.router,         tags=["legal"])
app.include_router(api_consent.router,       tags=["consent"])
app.include_router(api_account.router,       tags=["account"])
app.include_router(api_reachy.router,        tags=["reachy"])
app.include_router(api_device.router,        tags=["device"])
app.include_router(api_conversations.router, tags=["conversations"])
app.include_router(api_memory.router,        tags=["memory"])
app.include_router(api_dose_video.router,    tags=["dose-video"])
app.include_router(api_dose_video.media_router, tags=["dose-video"])
app.include_router(api_ai.router,            tags=["ai-connections"])
app.include_router(api_line_admin.router,    tags=["line-admin"])
app.include_router(api_live_admin.router,     tags=["live-admin"])
app.include_router(api_line_drafts.router,   tags=["line-drafts"])
app.include_router(family_call_router.router, tags=["family-call"])   # public: the token is the key; off unless FAMILY_CALL


# ── Health check (must be before catch-all) ──────────────────────────────────
@app.get("/health")
async def health():
    """Health check for deployments."""
    await startup_report.refresh_line()
    return {
        "status": "ok",
        "face_recognition": FaceRecognitionService._available,
        "emotion": EmotionService._available,
        "ocr": OCRService._available,
        "line": LineService._available,
        "intake_detection": IntakeDetectionService._available,
        "landmarks": LandmarkService._available,
        "liveness": LivenessService.get_instance().available,
        "startup": startup_report.summary(),   # the [STARTUP] stages, for scripts/medcare-boot.ps1
    }


# ── React SPA serving ────────────────────────────────────────────────────────
# Serve the built React app for all non-API routes.
WEB_DIR = "static/web"

def _page() -> FileResponse:
    # no-cache: asked for again each time, so an update shows at once (13 Dec 2026: Kebbi kept the old page). The
    # files it names have their content's hash in their names and may be kept.
    return FileResponse(os.path.join(WEB_DIR, "index.html"), headers={"Cache-Control": "no-cache"})


@app.get("/")
async def root():
    return _page()

@app.get("/{full_path:path}")
async def serve_spa(full_path: str):
    # Unknown API endpoints must not look like a successful SPA response.
    if full_path == "api" or full_path.startswith("api/"):
        return JSONResponse({"detail": "Not Found"}, status_code=404)
    # Serve actual files (assets, favicon, etc.) if they exist.
    file_path = os.path.join(WEB_DIR, full_path)
    if os.path.isfile(file_path):
        return FileResponse(file_path)
    # SPA fallback: return index.html so React Router handles the path.
    return _page()
