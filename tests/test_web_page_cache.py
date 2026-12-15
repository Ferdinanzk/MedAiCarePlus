"""The page itself is asked for again each time, so an update shows at once; its hashed files may be kept."""
import pytest
from fastapi.testclient import TestClient


@pytest.mark.parametrize("path", ["/", "/settings"])
def test_the_page_is_never_shown_from_an_old_copy(monkeypatch, tmp_path, path):
    from app import main
    (tmp_path / "index.html").write_text("<html></html>", encoding="utf-8")
    monkeypatch.setattr(main, "WEB_DIR", str(tmp_path))
    answer = TestClient(main.app).get(path)
    assert answer.status_code == 200 and answer.headers["cache-control"] == "no-cache"
