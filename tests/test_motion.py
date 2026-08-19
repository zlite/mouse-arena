import cv2
import numpy as np

from camera_viewer.motion import MotionDetector


def _settle(detector: MotionDetector, frame: np.ndarray) -> None:
    for _ in range(12):
        detector.detect(frame)


def test_boxes_motion_covering_at_least_five_percent() -> None:
    detector = MotionDetector(analysis_width=100, frame_stride=1, warmup_samples=5, persistence_samples=1)
    background = np.zeros((100, 100, 3), dtype=np.uint8)
    _settle(detector, background)
    moving = background.copy()
    cv2.rectangle(moving, (20, 20), (49, 39), (255, 255, 255), -1)

    boxes = detector.detect(moving)

    assert len(boxes) == 1
    x, y, width, height = boxes[0]
    assert x <= 20 and y <= 20
    assert x + width >= 50 and y + height >= 40


def test_ignores_motion_smaller_than_five_percent() -> None:
    detector = MotionDetector(analysis_width=100, frame_stride=1, warmup_samples=5, persistence_samples=1)
    background = np.zeros((100, 100, 3), dtype=np.uint8)
    _settle(detector, background)
    moving = background.copy()
    cv2.rectangle(moving, (20, 20), (29, 39), (255, 255, 255), -1)

    assert detector.detect(moving) == []


def test_uses_object_box_area_when_motion_pixels_are_sparse() -> None:
    detector = MotionDetector(analysis_width=100, frame_stride=1, warmup_samples=5, persistence_samples=1)
    background = np.zeros((100, 100, 3), dtype=np.uint8)
    _settle(detector, background)
    moving = background.copy()
    # Two narrow moving edges enclose a 10%-of-FoV object-sized region, while
    # the changed pixels themselves occupy far less than 5%.
    cv2.rectangle(moving, (10, 20), (12, 69), (255, 255, 255), -1)
    cv2.rectangle(moving, (28, 20), (30, 69), (255, 255, 255), -1)

    boxes = detector.detect(moving)

    assert boxes


def test_threshold_controls_update_detector() -> None:
    detector = MotionDetector()

    detector.set_minimum_area_percent(8)
    detector.set_variance_threshold(32)
    detector.set_persistence_samples(4)
    detector.set_box_hold_seconds(1.5)

    assert detector.minimum_area_ratio == 0.08
    assert detector.variance_threshold == 32
    assert detector.persistence_samples == 4
    assert detector.box_hold_seconds == 1.5


def test_requires_persistent_motion_and_holds_last_box() -> None:
    now = [0.0]
    detector = MotionDetector(
        analysis_width=100,
        frame_stride=1,
        warmup_samples=5,
        persistence_samples=2,
        box_hold_seconds=1.0,
        clock=lambda: now[0],
    )
    background = np.zeros((100, 100, 3), dtype=np.uint8)
    _settle(detector, background)
    moving = background.copy()
    cv2.rectangle(moving, (20, 20), (49, 39), (255, 255, 255), -1)

    assert detector.detect(moving) == []
    detected = detector.detect(moving)
    assert detected

    now[0] = 0.5
    assert detector.detect(background) == detected
    now[0] = 1.1
    assert detector.detect(background) == []
