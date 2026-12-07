"""One OCR timeout policy, with the existing caller answers preserved."""

import ast
import asyncio
from contextlib import asynccontextmanager
import json
from pathlib import Path
import threading
from types import SimpleNamespace

import pytest

from app.services import ocr_service


def test_ocr_timeout_has_one_owner():
    app = Path(__file__).resolve().parents[1] / "app"
    copies = []
    for path in sorted(app.rglob("*.py")):
        if path == app / "services" / "ocr_service.py":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8-sig"), filename=str(path))
        # Both ternary and statement forms; qualified constants are covered too.
        for node in ast.walk(tree):
            if isinstance(node, (ast.IfExp, ast.If)):
                names = {part.id for part in ast.walk(node) if isinstance(part, ast.Name)}
                names.update(part.attr for part in ast.walk(node) if isinstance(part, ast.Attribute))
                if {"OCR_GEMINI_IMAGE_BUDGET", "OLLAMA_TIMEOUT"} <= names:
                    copies.append(f"{path.relative_to(app)}:{node.lineno}")
    assert not copies, f"Use ocr_service.read_image: {copies}"


@pytest.mark.parametrize("key", ["present", ""])
@pytest.mark.parametrize("outcome", ["result", "timeout", "service_error"])
def test_read_image_preserves_result_and_exception_identity(monkeypatch, key, outcome):
    result = {"med_name": "test"}
    error = (asyncio.TimeoutError() if outcome == "timeout" else
             ocr_service.OCRServiceError("invalid_image", "Not an image", 400))
    calls, timeouts = [], []
    main_thread = threading.get_ident()

    def process_image(data):
        calls.append((data, threading.get_ident()))
        if outcome != "result":
            raise error
        return result

    real_wait = asyncio.wait_for

    async def wait_for(coro, timeout):
        timeouts.append(timeout)
        return await real_wait(coro, timeout)

    monkeypatch.setattr(ocr_service.asyncio, "wait_for", wait_for)
    svc = SimpleNamespace(gemini_api_key=key, process_image=process_image)
    if outcome == "result":
        assert asyncio.run(ocr_service.read_image(svc, b"photo")) is result
    else:
        with pytest.raises(type(error)) as caught:
            asyncio.run(ocr_service.read_image(svc, b"photo"))
        if outcome == "service_error":
            assert caught.value is error
        # asyncio.wait_for hands back its own TimeoutError object, as the old wait_for(to_thread(...)) did
    assert calls[0][0] == b"photo" and calls[0][1] != main_thread
    assert len(calls) == 1
    assert timeouts == [ocr_service.OCR_GEMINI_IMAGE_BUDGET if key else ocr_service.OLLAMA_TIMEOUT]


@pytest.mark.parametrize("caller", ["api", "legacy", "line"])
@pytest.mark.parametrize("key", ["present", ""])
@pytest.mark.parametrize("outcome", ["result", "timeout", "service_error"])
def test_callers_keep_timeout_result_and_error_answers(monkeypatch, caller, key, outcome):
    from app.routers import api_ocr, ocr
    from app.services import line_photo

    result = {"med_name": "test"}
    error = ocr_service.OCRServiceError("invalid_image", "Not an image", 400)
    seen, saved, failures, timeouts = [], [], [], []

    def process_image(data):
        seen.append(data)
        if outcome == "timeout":
            raise asyncio.TimeoutError()
        if outcome == "service_error":
            raise error
        return result

    svc = SimpleNamespace(gemini_api_key=key, process_image=process_image)
    monkeypatch.setattr(ocr_service.OCRService, "get_instance", lambda: svc)
    monkeypatch.setattr(ocr, "current_user", lambda request: {"u_id": 7})
    real_wait = asyncio.wait_for

    async def wait_for(coro, timeout):
        timeouts.append(timeout)
        return await real_wait(coro, timeout)

    monkeypatch.setattr(ocr_service.asyncio, "wait_for", wait_for)

    class Upload:
        async def read(self):
            return b"photo"

    class Conn:
        @asynccontextmanager
        async def transaction(self):
            yield

        async def execute(self, query, draft_id, payload):
            saved.append(json.loads(payload))

    @asynccontextmanager
    async def acquire():
        yield Conn()

    async def active(*args):
        return []

    async def answer(*args):
        pass

    async def fail(*args):
        failures.append(args[6:8])
        return args[5]

    if caller == "line":
        line = SimpleNamespace(start_loading=lambda *args: None, get_content=lambda *args: ("ok", b"photo"))
        monkeypatch.setattr(line_photo.LineService, "get_instance", lambda: line)
        monkeypatch.setattr(line_photo, "get_pool", lambda: SimpleNamespace(acquire=acquire))
        monkeypatch.setattr(line_photo, "_active_medicines", active)
        monkeypatch.setattr(line_photo, "_answer", answer)
        monkeypatch.setattr(line_photo, "_fail", fail)
        monkeypatch.setattr(line_photo, "list_messages", lambda *args: [])
        monkeypatch.setattr(line_photo.outbox, "wake", lambda: None)
        response = asyncio.run(line_photo._process("draft", 7, "sender", "message", None, None))
        if outcome == "result":
            assert response == "read" and saved == [result] and not failures
        elif outcome == "timeout":
            assert response == "busy" and failures == [("ocr_timeout", line_photo.BUSY_TEXT)]
        else:
            assert response == "unreadable" and failures == [(error.code, line_photo.UNREADABLE_TEXT)]
    else:
        response = asyncio.run(api_ocr.parse_prescription(file=Upload(), user={"u_id": 7}) if caller == "api"
                               else ocr.upload_prescription(request=object(), file=Upload()))
        if outcome == "result":
            assert (response if caller == "api" else json.loads(response.body)) == result
        elif outcome == "timeout":
            assert response.status_code == 504
            assert json.loads(response.body) == {
                "error": "OCR exceeded its time limit. Please retry.", "code": "ocr_provider_timeout"}
        else:
            assert response.status_code == error.status_code
            assert json.loads(response.body) == {"error": error.message, "code": error.code}
    assert seen == [b"photo"]
    assert timeouts == [ocr_service.OCR_GEMINI_IMAGE_BUDGET if key else ocr_service.OLLAMA_TIMEOUT]
