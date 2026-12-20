"""The start (app/main.py lifespan): .env's OpenRouter key fills keyless OpenRouter connections after the first-start
copy and before the settings are loaded, and each job left with no usable model is logged once; the listener's models
(SenseVoice) load with the live voice test whatever LIVE_ATTENTION says (the wake call's name check)."""

import asyncio
import sys
import types

_asyncpg_stub = types.ModuleType("asyncpg")
_asyncpg_stub.Pool = object
sys.modules.setdefault("asyncpg", _asyncpg_stub)

from app import config
from app.services import ai_profile, ai_settings, ai_store

ENV_KEY = "sk-or-v1-envSTART-8642"


def _snapshot():
    """The reply job's model has a key; the safety and after-chat model's OpenRouter connection has none."""
    openai = ai_settings.Connection(1, "OpenAI", "openai", ai_profile.BASE_URLS["openai"], "sk-proj-k-1234", "1234",
                                    True, "OpenAI")
    openrouter = ai_settings.Connection(2, "OpenRouter", "openrouter", ai_profile.BASE_URLS["openrouter"], "", None,
                                        True, "OpenRouter")
    models = {11: ai_settings.Model(11, 1, "gpt-5.4-mini", "OpenAI", "USA", "30 days",
                                    ai_profile.starting_profile("openai")),
              21: ai_settings.Model(21, 2, "google/gemini-2.5-flash", "Google", "global", "not kept",
                                    ai_profile.starting_profile("openrouter"))}
    return ai_settings.Snapshot({1: openai, 2: openrouter}, models,
                                {"reply": (11, None), "safety": (21, None), "after_chat": (21, None)})


class Pool:
    def acquire(self):
        class Ctx:
            async def __aenter__(self):
                return "conn"

            async def __aexit__(self, *exc):
                return False
        return Ctx()


def _quiet_start(monkeypatch, calls):
    """The lifespan with no database, no network and no model services: `calls` records the AI setup's steps."""
    from app import main

    async def nothing(*args):
        return None

    async def seed(conn):
        calls.append("seed")
        return False

    async def fill(api_key):
        calls.append(("fill", api_key))
        return 0

    async def load(conn):
        calls.append("load")
        return _snapshot()

    def check(snapshot):
        calls.append("check")
        return []

    monkeypatch.setattr(config, "OPENROUTER_API_KEY", ENV_KEY)
    monkeypatch.setattr(ai_settings, "_snapshot", None)
    monkeypatch.setattr(main, "run_startup_checks", lambda: [])
    monkeypatch.setattr(main, "init_pool", nothing)
    monkeypatch.setattr(main, "close_pool", nothing)
    monkeypatch.setattr(main, "get_pool", lambda: Pool())
    monkeypatch.setattr(main, "check_restore_state", nothing)
    monkeypatch.setattr(main, "check_ai_settings", check)
    monkeypatch.setattr(main, "register_documents", nothing)
    monkeypatch.setattr(ai_store, "seed_from_env", seed)
    monkeypatch.setattr(ai_store, "fill_openrouter_keys_from_env", fill)
    monkeypatch.setattr(ai_store, "load", load)
    monkeypatch.setattr(main.line_pause, "load", nothing)

    async def sweep(conn):   # the LINE photo reads a restart cut off: a failure there never stops the start
        calls.append("sweep")
        raise RuntimeError("sweepSECRET")

    monkeypatch.setattr(main.line_photo, "sweep_stale", sweep)
    for service in ("FaceRecognitionService", "EmotionService", "OCRService", "LineService",
                    "IntakeDetectionService", "LandmarkService"):
        monkeypatch.setattr(main, service, types.SimpleNamespace(get_instance=lambda: None))
    monkeypatch.setattr(main.face_vectors, "reload", nothing)                       # no database here
    monkeypatch.setattr(main.face_vectors, "photos_without_vectors", nothing)
    monkeypatch.setattr(main.face_vectors, "to_ask", nothing)
    for name in ("start_scheduler", "stop_scheduler"):
        monkeypatch.setattr(main, name, lambda: None)
    for name in ("start_dispatcher", "stop_dispatcher"):
        monkeypatch.setattr(main, name, nothing)
    monkeypatch.setattr(main.reminders, "reload", nothing)                          # no database here
    monkeypatch.setattr(main.startup_report, "finish_in_background", lambda *a, **k: None)   # no network probes


async def _start_and_stop():
    from app import main

    async with main.lifespan(main.app):
        pass


def test_the_start_fills_keys_after_the_first_start_copy_and_warns_per_unusable_job(monkeypatch, caplog):
    calls = []
    _quiet_start(monkeypatch, calls)
    with caplog.at_level("WARNING"):
        asyncio.run(_start_and_stop())
    assert calls == ["seed", ("fill", ENV_KEY), "load", "sweep", "check"]
    assert "[LINE] photo: the start-up sweep failed (RuntimeError)" in caplog.text and "sweepSECRET" not in caplog.text
    unusable = [record.getMessage() for record in caplog.records
                if record.levelname == "WARNING" and "no usable model" in record.getMessage()]
    assert len(unusable) == 2 and "AI job safety" in unusable[0] and "AI job after_chat" in unusable[1]
    assert "envSTART" not in caplog.text


def test_the_apps_own_info_lines_reach_the_container_log():
    # Nothing configured logging, so Python dropped every INFO line: the robot identity log and the .env key-fill note
    # never reached `docker compose logs` (seen live on 12 Oct). The server's own loggers ("app.*") log INFO.
    import logging
    import app.main  # noqa: F401  (importing the app sets the levels)
    assert logging.getLogger("app.services.monitor_service").isEnabledFor(logging.INFO)
    assert logging.getLogger("app.services.ai_store").isEnabledFor(logging.INFO)
    assert logging.getLogger().handlers, "the root logger needs a handler for the app's lines to be printed"


def test_the_listeners_models_load_with_the_live_voice_test_whatever_live_attention_says(monkeypatch):
    """The wake call's name check (services/wake.py) needs SenseVoice even with LIVE_ATTENTION off: the heartbeat's
    wake_call (wake.models_ready) never loads it, so without this load it stays false and no idle wake ever runs."""
    from app.services import side_talk, voice_emotion

    _quiet_start(monkeypatch, [])
    loads = []

    def get(cls):
        loads.append(cls)
        return types.SimpleNamespace(names=True, words=True)

    monkeypatch.setattr(side_talk.Models, "get", classmethod(get))
    monkeypatch.setattr(voice_emotion.VoiceEmotionModel, "get",
                        classmethod(lambda cls: types.SimpleNamespace(available=False)))
    monkeypatch.setattr(config, "LIVE_VOICE_TEST", True)
    monkeypatch.setattr(config, "LIVE_ATTENTION", "off")
    monkeypatch.setattr(config, "FAMILY_CALL", False)
    asyncio.run(_start_and_stop())
    assert loads == [side_talk.Models]
    monkeypatch.setattr(config, "LIVE_VOICE_TEST", False)                           # neither switch: never loaded
    asyncio.run(_start_and_stop())
    assert loads == [side_talk.Models]
