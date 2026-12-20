import logging
import os
from pathlib import Path

_HERE = Path(__file__).resolve().parent.parent   # MedAiCarePlus/
_AI_ROOT = _HERE.parent

# Optional immediate LINE invitation for manually requested medicine visits.
# Every medicine patient search has a fifteen-second limit, regardless of this switch.
REACHY_DEMO_MODE = os.getenv("REACHY_DEMO_MODE", "0") == "1"

FACE_REC_BASE = Path(os.getenv(
    "FACE_REC_BASE",
    str(_HERE / "models" / "face_recognition")
))
FACE_GALLERY_DIR  = FACE_REC_BASE / "face_gallery"
INTEL_MODELS_DIR  = FACE_REC_BASE / "intel"
FACE_DET_MODEL    = INTEL_MODELS_DIR / "face-detection-adas-0001" / "FP32" / "face-detection-adas-0001.xml"
LANDMARKS_MODEL   = INTEL_MODELS_DIR / "landmarks-regression-retail-0009" / "FP32" / "landmarks-regression-retail-0009.xml"
# Whose face it is (services/arcface.py; models/face_recognition/arcface/SOURCE.md): downloaded, never in git.
ARCFACE_MODEL_PATH = Path(os.getenv(
    "ARCFACE_MODEL_PATH",
    str(FACE_REC_BASE / "arcface" / "w600k_r50.onnx")
))

EMOTION_MODEL_PATH = Path(os.getenv(
    "EMOTION_MODEL_PATH",
    str(_HERE / "models" / "emotion_seed43" / "model_fp32.onnx")
))

# Speech emotion from the patient's voice in a live chat (services/voice_emotion.py; models/voice_emotion/README.md).
# Optional: without the file the mood note reads the words and the face only.
VOICE_EMOTION_MODEL_PATH = Path(os.getenv(
    "VOICE_EMOTION_MODEL_PATH",
    str(_HERE / "models" / "voice_emotion" / "ser_ecapa_v3.onnx")
))

# MediaPipe face/hand/pose landmark models as ONNX, for camera frames the Reachy streams to the server.
LANDMARK_MODEL_DIR = Path(os.getenv(
    "LANDMARK_MODEL_DIR",
    str(_HERE / "models" / "landmarks")
))

# Monocular depth for the hand-at-the-lips check on the robot's frames (services/landmarks/depth.py). Optional:
# a missing file turns the check off. DEPTH_INPUT_SIZE is the model input's long side in pixels (a multiple of
# 14); DEPTH_EVERY is how often it runs while a hand is near a face (every Nth frame).
DEPTH_MODEL_PATH = Path(os.getenv(
    "DEPTH_MODEL_PATH",
    str(_HERE / "models" / "depth" / "depth_anything_v2_small.onnx")
))
DEPTH_INPUT_SIZE = int(os.getenv("DEPTH_INPUT_SIZE", "") or "266")
DEPTH_EVERY = int(os.getenv("DEPTH_EVERY", "") or "3")

# COCO object detector for what the hand at the mouth holds (services/landmarks/objects.py). Optional: a missing
# file turns it off. OBJECT_SCORE is the detection threshold; OBJECT_EVERY as DEPTH_EVERY.
OBJECT_MODEL_PATH = Path(os.getenv(
    "OBJECT_MODEL_PATH",
    str(_HERE / "models" / "objects" / "yolox_s.onnx")
))
OBJECT_SCORE = float(os.getenv("OBJECT_SCORE", "") or "0.5")
OBJECT_EVERY = int(os.getenv("OBJECT_EVERY", "") or "3")

YOLO_MODEL_PATH = Path(os.getenv(
    "YOLO_MODEL_PATH",
    str(_AI_ROOT / "segmentation" / "prescription_best_100_epo.pt")
))

DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://medai:medai@localhost:5432/medaicare")
OLLAMA_URL   = os.getenv("OLLAMA_URL",   "http://localhost:11434/api/generate")
# Prescription OCR needs only GEMINI_API_KEY (a secret: .env only, never committed); it serves every account.
# The default models are the pair that worked on 3-4 Oct 2026, when the earlier default gemini-3.8-flash answered
# every scan with 503 "high demand" (every account saw an all-N/A result). gemini-3.5-flash goes first because it
# read a real pharmacy receipt more accurately (4 Oct: 2 of 3 names exact, against 1 of 3 for flash-lite, which
# copied one row's name onto another), at 7-12 s a scan; flash-lite (2-3 s) is the fallback. docs/OCR.md has the
# measurements. The fallback is tried once when the primary is busy, times out or no longer exists; set
# OCR_GEMINI_FALLBACK_MODEL empty to turn it off.
OCR_DEFAULT_MODEL = "gemini-3.5-flash"
OCR_DEFAULT_FALLBACK_MODEL = "gemini-3.5-flash-lite"
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
OCR_MODEL = os.getenv("OCR_MODEL", "").strip() or OCR_DEFAULT_MODEL
OCR_GEMINI_FALLBACK_MODEL = os.getenv("OCR_GEMINI_FALLBACK_MODEL", OCR_DEFAULT_FALLBACK_MODEL).strip()
# Seconds per Gemini request: gemini-3.5-flash took up to 11.8 s on a three-medicine receipt, so 25 s leaves the
# fallback 20 s of the 45 s scan budget.
OCR_GEMINI_TIMEOUT = max(1, int(os.getenv("OCR_GEMINI_TIMEOUT", "") or "25"))
OCR_GEMINI_IMAGE_BUDGET = max(OCR_GEMINI_TIMEOUT, int(os.getenv("OCR_GEMINI_IMAGE_BUDGET", "") or "45"))   # per scan
SECRET_KEY   = os.getenv("SECRET_KEY",   "change-me-in-production-32chars!!")
DEVICE       = "CPU"
MEDCARE_TIMEZONE = os.getenv("MEDCARE_TIMEZONE", "Asia/Taipei")
# How early a scheduled dose may be started (robot reminder, camera session) or recorded as taken, at most: never
# before halfway from the same medicine's previous dose. Earlier, the server refuses (409 dose_not_due_yet) while the
# patient's overdose protection is on (the default); see services/dose_safety.py.
DOSE_EARLY_MINUTES = max(0, int(os.getenv("DOSE_EARLY_MINUTES", "") or "120"))

FACE_DET_CONFIDENCE  = float(os.getenv("FACE_DET_CONFIDENCE",  "0.6"))
FACE_MATCH_THRESHOLD = float(os.getenv("FACE_MATCH_THRESHOLD", "0.3"))
# Face login rules (services/face_login.py): main face area / frame area, second-largest / largest area (>= means two
# faces), frames per login, matches needed, liveness mode ("log" | "block") and its threshold.
FACE_MIN_AREA_RATIO    = float(os.getenv("FACE_MIN_AREA_RATIO",    "0.05"))
FACE_SECOND_FACE_RATIO = float(os.getenv("FACE_SECOND_FACE_RATIO", "0.70"))
FACE_LOGIN_FRAMES      = max(1, int(os.getenv("FACE_LOGIN_FRAMES", "5")))
# Clamped to 1..FACE_LOGIN_FRAMES: 0 would log anyone in without a match, more than the frames never matches.
FACE_LOGIN_MIN_MATCHES = min(FACE_LOGIN_FRAMES, max(1, int(os.getenv("FACE_LOGIN_MIN_MATCHES", "3"))))
# Lower-cased and trimmed; services.face_login.blocks_liveness / liveness_mode_problem say what a value means.
FACE_LIVENESS_MODE     = os.getenv("FACE_LIVENESS_MODE", "log").strip().lower()
# Passive liveness model (services/liveness_service.py): MiniFASNetV2 of Silent-Face-Anti-Spoofing, models/liveness/
# SOURCE.md. Its score is the probability the face is real. The source publishes no probability threshold: it calls a
# face real when "real" is the most likely of its 3 classes (argmax). 0.5 is the lowest threshold that always means
# that, so it is the default.
FACE_LIVENESS_MODEL = Path(os.getenv(
    "FACE_LIVENESS_MODEL",
    str(_HERE / "models" / "liveness" / "MiniFASNetV2.onnx")
))
FACE_LIVENESS_THRESHOLD = float(os.getenv("FACE_LIVENESS_THRESHOLD", "0.5"))
OLLAMA_TIMEOUT       = int(os.getenv("OLLAMA_TIMEOUT", "180"))
OLLAMA_MODELS        = ["gemini-3-flash-preview", "minicpm-v", "llama3.2-vision", "llava", "gemma3"]

# ── React frontend / Supabase integration ────────────────────────────────────
SUPABASE_URL       = os.getenv("SUPABASE_URL", "")
SUPABASE_JWT_SECRET = os.getenv("SUPABASE_JWT_SECRET", "")
FRONTEND_URL       = os.getenv("FRONTEND_URL", "http://localhost:5173")

# ── LINE Messaging API ───────────────────────────────────────────────────────
LINE_CHANNEL_ACCESS_TOKEN = os.getenv("LINE_CHANNEL_ACCESS_TOKEN", "")
LINE_CHANNEL_SECRET       = os.getenv("LINE_CHANNEL_SECRET", "")
LINE_API_URL = "https://api.line.me/v2/bot/message/push"
LINE_WEBHOOK_ENDPOINT_URL = "https://api.line.me/v2/bot/channel/webhook/endpoint"
def parse_admin_user_ids(raw: str) -> frozenset[int]:
    """Account numbers (u_id), comma-separated; an entry that is not a positive whole number is ignored."""
    ids = set()
    for entry in raw.split(","):
        entry = entry.strip()
        if not entry:
            continue
        if entry.isascii() and entry.isdigit() and int(entry) > 0:
            ids.add(int(entry))
        else:
            logging.getLogger(__name__).warning("ADMIN_USER_IDS: ignored an entry that is not an account number")
    return frozenset(ids)


# Accounts (by u_id) that may switch LINE medication reminders off and on. Not emails: registration does not verify them.
ADMIN_USER_IDS = parse_admin_user_ids(os.getenv("ADMIN_USER_IDS", ""))

# Dose videos for family (opt-in, consent kind 'video'). LINE has no upload API: the family's LINE app downloads
# each clip from PUBLIC_BASE_URL (https). Empty = the address of the LINE webhook (scripts/line-tunnel.ps1 sets it).
PUBLIC_BASE_URL = os.getenv("PUBLIC_BASE_URL", "").strip().rstrip("/")
# LINE medicine photo sessions (services/line_photo.py): how long a read list stays open, and the address the
# patient opens the web app at (the answer to LINE's Change items button then has a button that opens its Scan
# page). Empty = that answer only says to open the app; the public tunnel forwards only the LINE webhook and
# dose-video links, never the app.
LINE_PHOTO_SESSION_HOURS = max(1, min(72, int(os.getenv("LINE_PHOTO_SESSION_HOURS", "") or "24")))
_app_link = os.getenv("APP_LINK_URL", "").strip().rstrip("/")
APP_LINK_URL = _app_link if _app_link.startswith(("https://", "http://")) else ""
DOSE_VIDEO_DIR  = Path(os.getenv("DOSE_VIDEO_DIR", "/tmp/medcare_dose_videos"))
# Spoken medication prompts for the robot (services/med_clips.py): one WAV per medicine, position and language,
# rendered once with OpenAI's speech API through the live voice connection and kept here.
MED_CLIP_DIR    = Path(os.getenv("MED_CLIP_DIR", "/tmp/medcare_med_clips"))
# An image without the ArcFace file (the public one GitHub builds: its licence does not let us pass it on): the server
# gets the file itself (app/serve.py) and keeps it on the clips' volume, where the next image finds it.
if not os.getenv("ARCFACE_MODEL_PATH") and not ARCFACE_MODEL_PATH.is_file():
    ARCFACE_MODEL_PATH = MED_CLIP_DIR / "arcface" / ARCFACE_MODEL_PATH.name

# ── Deployment mode, legal notice, consent (Phase 1) ─────────────────────────
APP_ENV = os.getenv("APP_ENV", "dev").strip().lower()          # "dev" | "prod"
TERMS_VERSION = os.getenv("TERMS_VERSION", "2026-10")
LEGAL_DIR = _HERE / "app" / "legal"

# Fill-ins rendered into the legal notice; production refuses to start while
# the ones a published notice needs are empty (app/startup_checks.py).
OPERATOR_NAME            = os.getenv("OPERATOR_NAME", "")
OPERATOR_CONTACT         = os.getenv("OPERATOR_CONTACT", "")
TUNNEL_PROVIDER          = os.getenv("TUNNEL_PROVIDER", "")
# Conversation text goes robot → LLM_SERVICE (a router) → LLM_PROVIDER (the model company).
LLM_SERVICE              = os.getenv("LLM_SERVICE", "OpenRouter")
LLM_PROVIDER             = os.getenv("LLM_PROVIDER", "")
LLM_PROVIDER_REGION      = os.getenv("LLM_PROVIDER_REGION", "")
LLM_RETENTION            = os.getenv("LLM_RETENTION", "")
OPENROUTER_API_KEY       = os.getenv("OPENROUTER_API_KEY", "")
# Check-in replies try LLM_MODEL, then LLM_FALLBACK_MODEL, and give up (a fixed line) after LLM_DEADLINE_SECONDS.
LLM_MODEL                = os.getenv("LLM_MODEL", "google/gemini-2.5-flash-lite")
LLM_FALLBACK_MODEL       = os.getenv("LLM_FALLBACK_MODEL", "google/gemini-2.5-flash") or "google/gemini-2.5-flash"
LLM_DEADLINE_SECONDS     = float(os.getenv("LLM_DEADLINE_SECONDS", "") or "8")
# Optional OpenRouter provider routing: pin providers (comma-separated slugs) and refuse providers that store data.
# It applies to every call (reply, risk check, summary, memory) and to both models above.
OPENROUTER_PROVIDER_ONLY   = os.getenv("OPENROUTER_PROVIDER_ONLY", "")
OPENROUTER_DATA_COLLECTION = os.getenv("OPENROUTER_DATA_COLLECTION", "")   # "" | "allow" | "deny"
# Check-in replies know today's weather (services/context_info.py) from Open-Meteo, which needs no key. Only these
# coordinates are sent, so use a town's, not the patient's address. WEATHER_PLACE only names it in the logs; the
# language model never gets it. WEATHER_ENABLED=false or an empty coordinate turns the weather off; the date, time
# and holidays stay.
WEATHER_ENABLED          = os.getenv("WEATHER_ENABLED", "true").strip().lower() not in ("0", "false", "no", "off")
WEATHER_PLACE            = os.getenv("WEATHER_PLACE", "台北").strip()
WEATHER_LATITUDE         = os.getenv("WEATHER_LATITUDE", "25.0330").strip()
WEATHER_LONGITUDE        = os.getenv("WEATHER_LONGITUDE", "121.5654").strip()

REACHY_FEATURE_ENABLED  = os.getenv("REACHY_FEATURE_ENABLED", "").strip().lower() in ("1", "true", "yes")
RISK_CLASSIFIER_API_KEY = os.getenv("RISK_CLASSIFIER_API_KEY", "")

# Host-side copy of the deletion ledger, kept outside the backup rotation so a
# restore can re-apply deletions made after the backup was taken.
DELETION_LEDGER_FILE = Path(os.getenv("DELETION_LEDGER_FILE", "/ledger/deletion_ledger.jsonl"))

# ── Reachy robot (Phase 2) ───────────────────────────────────────────────────
PUBLIC_PORT = int(os.getenv("PUBLIC_PORT", "8000"))
DEVICE_PORT = int(os.getenv("DEVICE_PORT", "8001"))   # the LAN (DEVICE_BIND) or the proxy's robot door (8082) only
# Live voice check-ins with GPT-Live (spec 2026-10-12-live-voice-2a-design.md), for testing only: no patient notice
# covers them yet. Off (the default), no live path is reachable: no card switch or section, no task flag, and the
# robot's live WebSocket answers fallback.
LIVE_VOICE_TEST = os.getenv("LIVE_VOICE_TEST", "").strip().lower() in ("1", "true", "yes")
# The GPT-Live agent layer (services/gpt_live_config.py, agent_bridge.py, tool_registry.py): with LIVE_VOICE_TEST on,
# GPT-Live delegates robot and care actions (camera, gestures, today's doses, the family confirmation request,
# emotion, memory, family notes, the safety alert) to a Responses backend that calls the server's tools. Off (the
# default), the live chat runs as before, without tools.
LIVE_TOOLS = os.getenv("LIVE_TOOLS", "").strip().lower() in ("1", "true", "yes")
# The Responses model the delegation uses (the reference agent's default; set it to the model OpenAI offers).
LIVE_BACKEND_MODEL = os.getenv("LIVE_BACKEND_MODEL", "").strip() or "gpt-5.6-luna"
# The agent's vision tools (verify_medication, identify_medicine, describe_view) read the robot's camera frame with
# the prescription OCR's Gemini model: the frame leaves the server. Off (the default) those tools answer "vision_off"
# and nothing leaves; no patient notice covers it yet, so turn it on only on a test installation.
LIVE_VISION_CLOUD = os.getenv("LIVE_VISION_CLOUD", "").strip().lower() in ("1", "true", "yes")
# The attention gate in a companion live chat (services/attention.py, plan of 15 Nov 2026): GPT-Live hears only speech
# meant for 小慈 (its name, the patient facing it, the follow-up window, the patient alone); side talk goes to OpenAI as
# silence and is heard only on this server (services/side_talk.py). Per patient it follows the Reachy card's switch
# ("user".reachy_attention, on by default). "off" turns it off for everyone; "shadow" decides and logs but changes
# nothing (every word reaches GPT-Live as before), to measure how often 小慈 answers side talk.
LIVE_ATTENTION = os.getenv("LIVE_ATTENTION", "on").strip().lower()
if LIVE_ATTENTION not in ("on", "off", "shadow"):
    LIVE_ATTENTION = "on"
# Keep input attention filtering, but play every generated reply even if the
# camera loses the patient or a name is later classified as a sound-alike.
LIVE_PLAY_ALL_REPLIES = os.getenv("LIVE_PLAY_ALL_REPLIES", "0") == "1"
# Two more checks at each speech onset of a companion live chat (16 Nov 2026: a TV and bystanders kept GPT-Live
# listening), both measured before they decide anything. LIVE_MOUTH_GATE (attention.MOUTH_MOVE_MIN): the patient's
# lips must have moved in the last 1.5 s of landmark packets; "shadow" (the default) logs what it would decide and
# changes nothing, "on" makes a still mouth side talk, "off" does not measure it. LIVE_ENERGY_GATE
# (live_session.ENERGY_LEAD_SECONDS): a window louder than the room's noise floor must come just before the onset;
# "shadow" (the default) logs it, "on" makes a quieter onset side talk. Anything else is the default.
LIVE_MOUTH_GATE = os.getenv("LIVE_MOUTH_GATE", "shadow").strip().lower()
if LIVE_MOUTH_GATE not in ("off", "shadow", "on"):
    LIVE_MOUTH_GATE = "shadow"
LIVE_ENERGY_GATE = os.getenv("LIVE_ENERGY_GATE", "shadow").strip().lower()
if LIVE_ENERGY_GATE not in ("shadow", "on"):
    LIVE_ENERGY_GATE = "shadow"
# A reading of the patient's voice (services/voice_emotion.py) is always kept with their turn's emotion; this lets it
# also tell GPT-Live a mood note on its own. Off (the default) until the note no longer cuts GPT-Live's answer off
# (an instruction that lands as it begins to answer, AB_REPORT of 8 Nov 2026).
LIVE_VOICE_MOOD_NOTES = os.getenv("LIVE_VOICE_MOOD_NOTES", "").strip().lower() in ("1", "true", "yes")
ATTENTION_MODEL_DIR = Path(os.getenv("ATTENTION_MODEL_DIR", str(_HERE / "models" / "attention")))
# Family calls through the robot (services/family_call.py, 15 Nov 2026), for testing only: no patient notice covers a
# family member seeing and hearing the room yet. Off (the default), no alert carries a call link and every call route
# answers 404. On, a dose still not taken after FAMILY_CALL_AFTER_VISITS robot visits sends each verified family
# contact a private link that works for FAMILY_CALL_LINK_MINUTES; a call lasts at most FAMILY_CALL_MAX_MINUTES.
FAMILY_CALL = os.getenv("FAMILY_CALL", "").strip().lower() in ("1", "true", "yes")
FAMILY_CALL_AFTER_VISITS = max(1, int(os.getenv("FAMILY_CALL_AFTER_VISITS", "3") or 3))
FAMILY_CALL_LINK_MINUTES = max(5, int(os.getenv("FAMILY_CALL_LINK_MINUTES", "30") or 30))
FAMILY_CALL_MAX_MINUTES = max(1, int(os.getenv("FAMILY_CALL_MAX_MINUTES", "15") or 15))
