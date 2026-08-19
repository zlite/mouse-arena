from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

import av


@dataclass(frozen=True)
class CompressedFrame:
    captured_at: float
    data: bytes


class PacketRing:
    """Time- and byte-bounded compressed-frame ring."""

    def __init__(self, seconds: float = 5.0, maximum_bytes: int = 128 * 1024 * 1024) -> None:
        self.seconds = seconds
        self.maximum_bytes = maximum_bytes
        self.frames: deque[CompressedFrame] = deque()
        self.total_bytes = 0

    def append(self, frame: CompressedFrame) -> None:
        self.frames.append(frame)
        self.total_bytes += len(frame.data)
        cutoff = frame.captured_at - self.seconds
        while self.frames and (
            self.frames[0].captured_at < cutoff or self.total_bytes > self.maximum_bytes
        ):
            removed = self.frames.popleft()
            self.total_bytes -= len(removed.data)

    def snapshot(self) -> list[CompressedFrame]:
        return list(self.frames)


class MjpegRecorder:
    """Mux already-compressed MJPEG frames into a Matroska video."""

    def __init__(self, path: Path, template: av.VideoStream, fps: float) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self.container = av.open(str(path), mode="w", format="matroska")
        self.stream = self.container.add_stream_from_template(template)
        self.time_base = Fraction(1, 1000)
        self.stream.time_base = self.time_base
        self.frame_duration = max(1, round(1000 / max(1.0, fps)))
        self.first_captured_at: float | None = None
        self.last_pts = -1
        self.frame_count = 0
        self.closed = False

    def write(self, frame: CompressedFrame) -> None:
        if self.closed:
            return
        if self.first_captured_at is None:
            self.first_captured_at = frame.captured_at
        pts = max(self.last_pts + 1, round((frame.captured_at - self.first_captured_at) * 1000))
        packet = av.Packet(frame.data)
        packet.pts = pts
        packet.dts = pts
        packet.duration = self.frame_duration
        packet.time_base = self.time_base
        packet.stream = self.stream
        self.container.mux(packet)
        self.last_pts = pts
        self.frame_count += 1

    def close(self) -> None:
        if self.closed:
            return
        self.container.close()
        self.closed = True
