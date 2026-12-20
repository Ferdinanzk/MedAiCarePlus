"""The shared server's way in (docs/SERVER.md): a push to the branch deploy is built, tested and installed at night by
GitHub and Watchtower, with nobody watching. What that needs from this repository is checked here, so also by GitHub."""

import re
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
WORKFLOW = (REPO / ".github/workflows/deploy.yml").read_text(encoding="utf-8")


def test_the_public_image_never_gets_the_arcface_file():
    """Its licence is for non-commercial research only, and the image is public for ever (docs/SERVER.md)."""
    assert "fetch_face_model" not in WORKFLOW and "insightface" not in WORKFLOW
    assert '! find / -xdev -name "w600k_r50*"' in WORKFLOW


def test_the_robot_app_is_pinned_to_one_exact_commit():
    assert len(re.findall(r"repository: Pearlyjam21/medcare-reachy-bridge\s+ref: [0-9a-f]{40}\s", WORKFLOW)) == 1


def test_the_shared_servers_line_bot_is_named_once_and_has_its_picture():
    bots = re.findall(r"^  LINE_BOT: (\w+)", WORKFLOW, re.M)
    assert len(bots) == 1 and WORKFLOW.count(bots[0]) == 1
    assert (REPO / f"frontend_source/public/line-bot-qr-{bots[0]}.png").is_file()
    assert "VITE_LINE_BOT=$LINE_BOT" in WORKFLOW
    owner = (REPO / "frontend_source/src/lib/line-bot.ts").read_text(encoding="utf-8")
    assert "import.meta.env?.VITE_LINE_BOT" in owner and bots[0] not in owner
