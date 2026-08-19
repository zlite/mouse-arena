from __future__ import annotations

import json
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable

from .motion import BoundingBox


@dataclass
class ActiveEvent:
    event_id: str
    directory: Path
    started_at: str
    started_monotonic: float
    last_motion_monotonic: float
    trigger_cameras: list[str]
    participating_cameras: set[str] = field(default_factory=set)
    video_files: dict[str, str] = field(default_factory=dict)
    detection_count: int = 0


class EventCoordinator:
    """Fuse per-camera motion into durable multi-camera events."""

    def __init__(
        self,
        output_root: Path,
        coincidence_seconds: float = 1.0,
        quiet_seconds: float = 3.0,
        pre_roll_seconds: float = 5.0,
        monotonic_clock: Callable[[], float] = time.monotonic,
        wall_clock: Callable[[], datetime] = lambda: datetime.now().astimezone(),
    ) -> None:
        self.output_root = output_root
        self.coincidence_seconds = coincidence_seconds
        self.quiet_seconds = quiet_seconds
        self.pre_roll_seconds = pre_roll_seconds
        self.monotonic_clock = monotonic_clock
        self.wall_clock = wall_clock
        self.recent: deque[dict] = deque()
        self.last_motion: dict[str, float] = {}
        self.active: ActiveEvent | None = None

    def observe(self, camera: str, boxes: list[BoundingBox]) -> str | None:
        if not boxes:
            return None

        now = self.monotonic_clock()
        wall_time = self.wall_clock().isoformat(timespec="milliseconds")
        record = {
            "timestamp": wall_time,
            "monotonic": now,
            "camera": camera,
            "boxes": [list(box) for box in boxes],
        }
        self.recent.append(record)
        self.last_motion[camera] = now
        self._prune_recent(now)

        if self.active is None:
            trigger_cameras = sorted(
                camera_id
                for camera_id, detected_at in self.last_motion.items()
                if now - detected_at <= self.coincidence_seconds
            )
            if len(trigger_cameras) < 2:
                return None
            self._start_event(now, wall_time, trigger_cameras)
            return "started"

        self.active.last_motion_monotonic = now
        self.active.participating_cameras.add(camera)
        self._append_detection(record)
        return None

    def poll(self) -> Path | None:
        if not self.ready_to_finish():
            return None
        return self._finish_event()

    def ready_to_finish(self) -> bool:
        return self.active is not None and (
            self.monotonic_clock() - self.active.last_motion_monotonic >= self.quiet_seconds
        )

    def finish(self) -> Path | None:
        if self.active is None:
            return None
        return self._finish_event()

    def register_video(self, camera: str, filename: str) -> None:
        if self.active is None:
            return
        self.active.video_files[camera] = filename
        self._write_metadata(completed=False)

    def close(self) -> Path | None:
        """Finalize an active event during an orderly application shutdown."""
        if self.active is None:
            return None
        return self._finish_event()

    def _start_event(self, now: float, wall_time: str, trigger_cameras: list[str]) -> None:
        stamp = self.wall_clock().strftime("%Y-%m-%dT%H-%M-%S.%f%z")
        event_id = f"{stamp[:-8]}{stamp[-5:]}"
        directory = self.output_root / f"{event_id}.inprogress"
        directory.mkdir(parents=True, exist_ok=False)
        self.active = ActiveEvent(
            event_id=event_id,
            directory=directory,
            started_at=wall_time,
            started_monotonic=now,
            last_motion_monotonic=now,
            trigger_cameras=trigger_cameras,
            participating_cameras=set(trigger_cameras),
        )
        cutoff = now - self.pre_roll_seconds
        for record in self.recent:
            if record["monotonic"] >= cutoff:
                self._append_detection(record)
        self._write_metadata(completed=False)

    def _append_detection(self, record: dict) -> None:
        assert self.active is not None
        with (self.active.directory / "detections.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(record, separators=(",", ":")) + "\n")
        self.active.detection_count += 1

    def _finish_event(self) -> Path:
        assert self.active is not None
        self._write_metadata(completed=True)
        final_directory = self.active.directory.with_name(self.active.event_id)
        self.active.directory.rename(final_directory)
        self.active = None
        return final_directory

    def _write_metadata(self, completed: bool) -> None:
        assert self.active is not None
        now = self.monotonic_clock()
        metadata = {
            "schema_version": 1,
            "event_id": self.active.event_id,
            "status": "complete" if completed else "active",
            "video_status": "complete" if completed and self.active.video_files else (
                "recording" if self.active.video_files else "metadata-only"
            ),
            "started_at": self.active.started_at,
            "ended_at": self.wall_clock().isoformat(timespec="milliseconds") if completed else None,
            "duration_seconds": round(now - self.active.started_monotonic, 3) if completed else None,
            "trigger_cameras": self.active.trigger_cameras,
            "participating_cameras": sorted(self.active.participating_cameras),
            "video_files": dict(sorted(self.active.video_files.items())),
            "detection_count": self.active.detection_count,
            "settings": {
                "coincidence_seconds": self.coincidence_seconds,
                "quiet_seconds": self.quiet_seconds,
                "pre_roll_seconds": self.pre_roll_seconds,
            },
        }
        target = self.active.directory / "metadata.json"
        temporary = target.with_suffix(".json.tmp")
        temporary.write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
        temporary.replace(target)

    def _prune_recent(self, now: float) -> None:
        cutoff = now - max(self.pre_roll_seconds, self.coincidence_seconds)
        while self.recent and self.recent[0]["monotonic"] < cutoff:
            self.recent.popleft()
        stale = [camera for camera, detected_at in self.last_motion.items() if detected_at < cutoff]
        for camera in stale:
            del self.last_motion[camera]
