"""A "palm touch" needs an open hand (16 Nov 2026, intake_detection.build_temporal_observations): the knuckles in the
mouth box with no recognised grip are a contradiction only when at least PALM_TOUCH_MIN_EXTENDED (3) of the four
fingers are extended. A natural pinch with a bent index finger, which the grip recogniser reads as a fist, no longer
caps a real intake at 0.48; a flat palm over the mouth (a cough, a yawn, a wipe) is still a contradiction."""

import pytest

from app.services import intake_detection
from app.services.intake_detection import PALM_TOUCH_MIN_EXTENDED, build_temporal_observations
from app.services.intake_temporal import Observation, TemporalIntakePipeline


class _Detector:
    """Stands in for PillIngestionDetector: a fixed mouth and one hand with the given features."""

    def __init__(self, **hand):
        self.hand = hand

    def compute_mouth_geometry(self, face_landmarks, width, height):
        return {"mouth_open_ratio": 0.4, "width": 40.0, "mouth_open": True}

    def compute_hand_features(self, hand_landmarks, mouth_geom, width, height):
        features = {"palm_center": (320, 300), "fingertip_to_mouth_norm": 0.3, "in_mouth_zone": True,
                    "flat_palm": False, "mouth_occlusion_score": 0.5, "palm_center_in_mouth_roi": True,
                    "holding_object": False, "pinch": False, "extended_count": 1}
        features.update(self.hand)
        return features


def _observation(**hand) -> Observation:
    _, observations = build_temporal_observations(_Detector(**hand), [{}] * 478, [[{}] * 21], 640, 480,
                                                  timestamp=1.0, temporal_stage="AT_MOUTH")
    assert len(observations) == 1
    return observations[0]


def test_the_default_needs_three_extended_fingers():
    assert PALM_TOUCH_MIN_EXTENDED == 3


@pytest.mark.parametrize("extended", [0, 1, 2])
def test_knuckles_in_the_mouth_box_of_a_closed_hand_are_no_contradiction(extended):
    # The bent-index pinch read as a fist (0-1 fingers out) or a half-open hand: the pill is being delivered.
    observation = _observation(extended_count=extended)
    assert observation.contradiction is False
    assert observation.style == "unknown"


@pytest.mark.parametrize("extended", [3, 4])
def test_knuckles_in_the_mouth_box_of_an_open_hand_stay_a_contradiction(extended):
    assert _observation(extended_count=extended).contradiction is True


def test_a_flat_palm_over_the_mouth_stays_a_contradiction():
    observation = _observation(extended_count=4, flat_palm=True, mouth_occlusion_score=0.45,
                               palm_center_in_mouth_roi=False)
    assert observation.contradiction is True
    assert observation.style == "palm_cover"


def test_a_recognised_grip_is_never_a_palm_touch():
    observation = _observation(extended_count=4, holding_object=True, pinch=True)
    assert observation.contradiction is False
    assert observation.delivery_like is True


def test_knuckles_outside_the_mouth_box_are_no_contradiction():
    assert _observation(extended_count=4, palm_center_in_mouth_roi=False).contradiction is False


def _gesture(contradiction: bool) -> dict:
    """A clean delivery (grip seen, mouth open, visible withdrawal) whose contact frames carry `contradiction`."""
    pipeline = TemporalIntakePipeline()
    distances = [2.0] * 8 + [1.5, 1.0, 0.6, 0.4, 0.4, 0.4, 0.4, 0.8, 1.3, 1.8, 2.0]
    for index, distance in enumerate(distances):
        at_mouth = distance <= 1.0
        result = pipeline.process(1000.0 + index / 15, True, [Observation(
            center=(0.5, 0.5), distance=distance, mouth_open=at_mouth, pinch=True, flat_palm=False,
            occlusion=0.5 if at_mouth else 0.0, contradiction=contradiction and at_mouth)], mouth_open=at_mouth)
        if result["decision"] != "none":
            return result
    raise AssertionError("the gesture made no event")


def test_without_the_contradiction_a_clean_delivery_reaches_the_high_band():
    result = _gesture(contradiction=False)
    assert (result["decision"], result["event_confidence"]) == ("confirmed", 0.82)


def test_with_the_contradiction_the_same_delivery_only_prompts():
    result = _gesture(contradiction=True)
    assert (result["decision"], result["event_confidence"]) == ("uncertain", 0.48)
    assert result["safety_contradiction"] is True


def test_the_module_constant_is_what_the_rule_reads(monkeypatch):
    monkeypatch.setattr(intake_detection, "PALM_TOUCH_MIN_EXTENDED", 1)
    assert _observation(extended_count=1).contradiction is True
