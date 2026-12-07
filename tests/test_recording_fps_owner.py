"""Recording and family explanations share a rate while preserving their types."""

from pathlib import Path
import re


APP = Path(__file__).resolve().parents[1] / "app"


def test_recording_rate_types_and_family_text_are_unchanged():
    from app.services import dose_confirmation, dose_report, monitor_service, recording_rules

    assert recording_rules.RECORDING_FPS == 12
    assert monitor_service.FPS_MIN == 12.0
    assert type(monitor_service.FPS_MIN) is float
    assert dose_report.NEEDED_FPS == dose_confirmation.FPS_NEEDED == recording_rules.RECORDING_FPS
    assert type(dose_report.NEEDED_FPS) is type(dose_confirmation.FPS_NEEDED) is int
    evidence = {"degraded": True, "landmark_fps": 10.2}
    report = dose_report.ai_estimate(0.56, evidence)
    expected = {
        "zh": "56%（不確定）", "en": "56% (uncertain)", "scored": True,
        "notes_zh": ["當時鏡頭畫面每秒只有 10.2 張（需要 12 張），AI 判斷僅供參考"],
        "notes_en": ["the camera ran at only 10.2 frames per second (it needs 12), "
                     "so treat the AI estimate with caution"],
    }
    assert report == expected
    reasons = dose_confirmation._reason("degraded", evidence)
    expected_reasons = ("鏡頭畫面不夠流暢，無法確認：每秒 10.2 張畫面，需要 12 張",
                        "the camera stream was not smooth enough to verify: 10.2 frames per second, 12 needed")
    assert tuple(text.encode("utf-8") for text in reasons) == tuple(
        text.encode("utf-8") for text in expected_reasons)


def test_recording_fps_has_one_owner():
    literal = re.compile(r"\b\w*FPS\w*\s*(?::[^=\n]+)?=\s*12(?:\.0)?\b", re.IGNORECASE)
    copies = []
    for path in APP.rglob("*.py"):
        if path == APP / "services" / "recording_rules.py":
            continue
        source = path.read_text(encoding="utf-8-sig")
        for match in literal.finditer(source):
            copies.append(f"{path.relative_to(APP)}:{source.count(chr(10), 0, match.start()) + 1}")
    assert not copies, f"Use recording_rules.RECORDING_FPS: {copies}"
