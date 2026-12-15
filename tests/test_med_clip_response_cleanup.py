"""A failed streamed clip must release its HTTP connection before a retry."""

import pytest

from test_med_clips import _streamed_wav
from app.services import med_clips


@pytest.mark.parametrize("outcome", ["success", "read_error", "invalid_wav", "http_error"])
def test_render_closes_each_streamed_response(monkeypatch, outcome):
    closed = []

    class Response:
        status_code = 503 if outcome == "http_error" else 200

        def iter_content(self, size):
            if outcome == "read_error":
                raise med_clips.requests.ConnectionError("stream disconnected")
            yield b"invalid" if outcome == "invalid_wav" else _streamed_wav(b"\0\0" * 24)

        def close(self):
            closed.append(self)

    response = Response()
    monkeypatch.setattr(med_clips.requests, "post", lambda *args, **kwargs: response)
    if outcome == "success":
        assert med_clips.render("hello", "marin", "fake-key", retries=0, total=10)[:4] == b"RIFF"
    else:
        with pytest.raises((ValueError, RuntimeError, med_clips.requests.RequestException)):
            med_clips.render("hello", "marin", "fake-key", retries=0, total=10)
    assert closed == [response]


def test_failed_stream_is_closed_before_the_next_attempt(monkeypatch):
    events = []

    class Response:
        status_code = 200

        def iter_content(self, size):
            raise med_clips.requests.ConnectionError("stream disconnected")
            yield  # make this a streaming iterator

        def close(self):
            events.append("close")

    def post(*args, **kwargs):
        events.append("post")
        return Response()

    monkeypatch.setattr(med_clips.requests, "post", post)
    with pytest.raises(med_clips.requests.ConnectionError):
        med_clips.render("hello", "marin", "fake-key", retries=1, total=10)
    assert events == ["post", "close", "post", "close"]
