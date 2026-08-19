from __future__ import annotations

import glob
import json
import os
import re
import subprocess
from dataclasses import dataclass


@dataclass(frozen=True)
class CameraMode:
    pixel_format: str
    width: int
    height: int
    fps: float

    @property
    def pixels(self) -> int:
        return self.width * self.height


@dataclass(frozen=True)
class CameraDevice:
    path: str
    name: str
    modes: tuple[CameraMode, ...]


def choose_best_mode(
    modes: list[CameraMode] | tuple[CameraMode, ...], target_fps: float = 30.0
) -> CameraMode | None:
    """Choose maximum resolution and compressed transport near target FPS."""
    if not modes:
        return None
    format_rank = {"H264": 3, "HEVC": 3, "MJPG": 2, "JPEG": 2, "YUYV": 1, "UYVY": 1}

    def fps_rank(mode: CameraMode) -> tuple[int, float]:
        # Prefer the fastest advertised rate at or below the target. If a
        # camera only advertises faster rates, choose its lowest one.
        if mode.fps <= target_fps:
            return 1, mode.fps
        return 0, -mode.fps

    return max(
        modes,
        key=lambda m: (m.pixels, format_rank.get(m.pixel_format, 0), *fps_rank(m)),
    )


def _run_json(path: str) -> dict:
    result = subprocess.run(
        ["v4l2-ctl", "--device", path, "--list-formats-ext", "--json"],
        check=True,
        capture_output=True,
        text=True,
        timeout=5,
    )
    return json.loads(result.stdout)


def _run_text(path: str) -> str:
    result = subprocess.run(
        ["v4l2-ctl", "--device", path, "--list-formats-ext"],
        check=True,
        capture_output=True,
        text=True,
        timeout=5,
    )
    return result.stdout


def _parse_text_modes(output: str) -> list[CameraMode]:
    modes: list[CameraMode] = []
    pixel_format = ""
    size: tuple[int, int] | None = None
    for line in output.splitlines():
        match = re.search(r"\[\d+\]:\s+'([^']+)'", line)
        if match:
            pixel_format, size = match.group(1), None
            continue
        match = re.search(r"Size:\s+Discrete\s+(\d+)x(\d+)", line)
        if match:
            size = int(match.group(1)), int(match.group(2))
            continue
        match = re.search(r"Interval:\s+Discrete\s+[\d.]+s\s+\(([\d.]+)\s+fps\)", line)
        if match and size:
            modes.append(CameraMode(pixel_format, *size, float(match.group(1))))
    return modes


def probe_modes(path: str) -> tuple[CameraMode, ...]:
    try:
        modes = _walk_modes(_run_json(path))
        if modes:
            return tuple(set(modes))
    except (subprocess.SubprocessError, json.JSONDecodeError):
        pass
    return tuple(set(_parse_text_modes(_run_text(path))))


def _walk_modes(value: object, current_format: str = "") -> list[CameraMode]:
    """Tolerantly extract modes from different v4l-utils JSON layouts."""
    found: list[CameraMode] = []
    if isinstance(value, list):
        for item in value:
            found.extend(_walk_modes(item, current_format))
        return found
    if not isinstance(value, dict):
        return found
    fmt = str(value.get("pixelformat", value.get("pixel_format", current_format))).strip("'")
    width, height = value.get("width"), value.get("height")
    if isinstance(width, int) and isinstance(height, int):
        fps_values = _fps_values(value)
        for fps in fps_values or [30.0]:
            found.append(CameraMode(fmt, width, height, fps))
    for child in value.values():
        if isinstance(child, (dict, list)):
            found.extend(_walk_modes(child, fmt))
    return found


def _fps_values(node: dict) -> list[float]:
    values: list[float] = []
    for key in ("fps", "frames_per_second"):
        raw = node.get(key)
        if isinstance(raw, (int, float)):
            values.append(float(raw))
    interval = node.get("interval") or node.get("frame_interval")
    if isinstance(interval, dict):
        numerator = interval.get("numerator", 1)
        denominator = interval.get("denominator", 0)
        if numerator and denominator:
            values.append(float(denominator) / float(numerator))
    return values


def discover_cameras(limit: int = 14) -> list[CameraDevice]:
    # by-path uniquely identifies the USB port even when multiple identical
    # cameras report the same (or no) serial number. Some udev versions then
    # create only one by-id link, which used to make this app find one camera.
    candidates = _camera_candidates()
    devices: list[CameraDevice] = []
    seen: set[str] = set()
    seen_physical: set[str] = set()
    for candidate in candidates:
        path = os.path.realpath(candidate)
        if path in seen:
            continue
        seen.add(path)
        physical = _physical_device_key(path)
        if physical in seen_physical:
            continue
        try:
            modes = probe_modes(path)
        except (FileNotFoundError, subprocess.SubprocessError, json.JSONDecodeError):
            modes = ()
        # UVC cameras commonly expose a second /dev/video node containing
        # timing metadata rather than frames. It advertises no capture modes
        # and must not consume one of the viewer's camera slots.
        if not modes:
            continue
        seen_physical.add(physical)
        devices.append(CameraDevice(path, os.path.basename(candidate), modes))
        if len(devices) == limit:
            break
    return devices


def _physical_device_key(video_path: str) -> str:
    """Return one key for all V4L2 interfaces exposed by one USB device."""
    name = os.path.basename(os.path.realpath(video_path))
    sysfs = os.path.realpath(f"/sys/class/video4linux/{name}/device")
    parts = sysfs.split("/")
    for index, part in enumerate(parts):
        # USB interface components look like 1-2.4.2:1.0. Strip the
        # interface suffix so MJPEG/H264/metadata nodes share one key.
        if re.fullmatch(r"\d+-[\d.]+:\d+\.\d+", part):
            return "/".join(parts[:index] + [part.split(":", 1)[0]])
    return sysfs


def _camera_candidates() -> list[str]:
    ordered: list[str] = []
    patterns = (
        "/dev/v4l/by-path/*-video-index0",
        "/dev/v4l/by-id/*-video-index0",
        "/dev/video*",
    )
    seen_targets: set[str] = set()
    for pattern in patterns:
        for candidate in sorted(glob.glob(pattern)):
            target = os.path.realpath(candidate)
            if target not in seen_targets:
                seen_targets.add(target)
                ordered.append(candidate)
    return ordered
