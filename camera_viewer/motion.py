from __future__ import annotations

import time
from collections.abc import Callable

import cv2
import numpy as np

BoundingBox = tuple[int, int, int, int]


class MotionDetector:
    """Low-cost motion detector operating on reduced grayscale frames."""

    def __init__(
        self,
        minimum_area_ratio: float = 0.05,
        variance_threshold: int = 24,
        persistence_samples: int = 2,
        box_hold_seconds: float = 0.5,
        analysis_width: int = 256,
        frame_stride: int = 3,
        warmup_samples: int = 10,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.minimum_area_ratio = minimum_area_ratio
        self.variance_threshold = variance_threshold
        self.applied_variance_threshold = variance_threshold
        self.persistence_samples = persistence_samples
        self.box_hold_seconds = box_hold_seconds
        self.analysis_width = analysis_width
        self.frame_stride = frame_stride
        self.warmup_samples = warmup_samples
        self.frame_number = 0
        self.samples = 0
        self.detection_streak = 0
        self.hold_until = 0.0
        self.clock = clock
        self.boxes: list[BoundingBox] = []
        self.subtractor = cv2.createBackgroundSubtractorMOG2(
            history=300,
            varThreshold=variance_threshold,
            detectShadows=False,
        )
        self.kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))

    def detect(self, frame: np.ndarray) -> list[BoundingBox]:
        """Return full-resolution boxes for large moving foreground regions."""
        self.frame_number += 1
        if self.frame_number % self.frame_stride:
            return self.boxes

        height, width = frame.shape[:2]
        sample_step = max(1, (width + self.analysis_width - 1) // self.analysis_width)
        # A strided view avoids resampling every pixel of a multi-megapixel frame.
        small = frame[::sample_step, ::sample_step]
        gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
        if self.variance_threshold != self.applied_variance_threshold:
            self.subtractor.setVarThreshold(self.variance_threshold)
            self.applied_variance_threshold = self.variance_threshold
        mask = self.subtractor.apply(gray)
        self.samples += 1

        # Ignore the initial foreground flash while the background model forms.
        if self.samples <= self.warmup_samples:
            self.detection_streak = 0
            self.boxes = []
            return self.boxes

        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, self.kernel)
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, self.kernel, iterations=2)
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        analysis_height, analysis_width = gray.shape
        minimum_box_area = self.minimum_area_ratio * analysis_width * analysis_height
        minimum_fragment_area = 0.001 * analysis_width * analysis_height

        boxes: list[BoundingBox] = []
        fragments: list[np.ndarray] = []
        for contour in contours:
            if cv2.contourArea(contour) < minimum_fragment_area:
                continue
            fragments.append(contour)
            x, y, box_width, box_height = cv2.boundingRect(contour)
            # The requirement is the object's apparent FoV size. Motion
            # subtraction often leaves only its leading and trailing edges,
            # so contour pixel area underestimates a slowly moving object.
            if box_width * box_height < minimum_box_area:
                continue
            boxes.append(
                (
                    x * sample_step,
                    y * sample_step,
                    min(width - x * sample_step, box_width * sample_step),
                    min(height - y * sample_step, box_height * sample_step),
                )
            )

        # A slowly moving object can appear as separate leading and trailing
        # edges. If no component qualifies alone, evaluate their combined
        # extent after rejecting tiny sensor-noise fragments.
        if not boxes and fragments:
            x, y, box_width, box_height = cv2.boundingRect(np.vstack(fragments))
            if box_width * box_height >= minimum_box_area:
                boxes.append(
                    (
                        x * sample_step,
                        y * sample_step,
                        min(width - x * sample_step, box_width * sample_step),
                        min(height - y * sample_step, box_height * sample_step),
                    )
                )

        now = self.clock()
        if boxes:
            self.detection_streak += 1
            if self.detection_streak >= self.persistence_samples:
                self.boxes = boxes
                self.hold_until = now + self.box_hold_seconds
        else:
            self.detection_streak = 0

        if self.detection_streak < self.persistence_samples and now > self.hold_until:
            self.boxes = []
        return self.boxes

    def set_minimum_area_percent(self, percent: int) -> None:
        self.minimum_area_ratio = percent / 100.0

    def set_variance_threshold(self, threshold: int) -> None:
        self.variance_threshold = threshold

    def set_persistence_samples(self, samples: int) -> None:
        self.persistence_samples = samples
        self.detection_streak = 0

    def set_box_hold_seconds(self, seconds: float) -> None:
        self.box_hold_seconds = seconds
