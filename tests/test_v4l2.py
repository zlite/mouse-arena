from camera_viewer.v4l2 import (
    CameraMode,
    _camera_candidates,
    _parse_text_modes,
    _physical_device_key,
    choose_best_mode,
)


def test_highest_resolution_wins() -> None:
    modes = [CameraMode("MJPG", 1920, 1080, 60), CameraMode("MJPG", 3840, 2160, 15)]
    assert choose_best_mode(modes) == modes[1]


def test_compressed_format_wins_at_same_resolution() -> None:
    modes = [CameraMode("YUYV", 3840, 2160, 30), CameraMode("MJPG", 3840, 2160, 30)]
    assert choose_best_mode(modes) == modes[1]


def test_target_fps_wins_over_excessive_rate() -> None:
    modes = [CameraMode("MJPG", 1920, 1080, 30), CameraMode("MJPG", 1920, 1080, 60)]
    assert choose_best_mode(modes) == modes[0]


def test_lowest_rate_wins_when_all_exceed_target() -> None:
    modes = [CameraMode("MJPG", 1920, 1200, 100), CameraMode("MJPG", 1920, 1200, 60)]
    assert choose_best_mode(modes) == modes[1]


def test_parses_legacy_v4l2_output() -> None:
    output = """
        [0]: 'MJPG' (Motion-JPEG)
            Size: Discrete 3840x2160
                Interval: Discrete 0.067s (15.000 fps)
    """
    assert _parse_text_modes(output) == [CameraMode("MJPG", 3840, 2160, 15.0)]


def test_candidates_prefer_unique_usb_paths(monkeypatch) -> None:
    found = {
        "/dev/v4l/by-path/*-video-index0": ["/dev/v4l/by-path/port-b", "/dev/v4l/by-path/port-a"],
        "/dev/v4l/by-id/*-video-index0": ["/dev/v4l/by-id/shared-serial"],
        "/dev/video*": ["/dev/video0", "/dev/video2"],
    }
    targets = {
        "/dev/v4l/by-path/port-a": "/dev/video0",
        "/dev/v4l/by-path/port-b": "/dev/video2",
        "/dev/v4l/by-id/shared-serial": "/dev/video0",
        "/dev/video0": "/dev/video0",
        "/dev/video2": "/dev/video2",
    }
    monkeypatch.setattr("glob.glob", lambda pattern: found[pattern])
    monkeypatch.setattr("os.path.realpath", lambda path: targets[path])
    assert _camera_candidates() == ["/dev/v4l/by-path/port-a", "/dev/v4l/by-path/port-b"]


def test_physical_key_deduplicates_multiple_stream_interfaces(monkeypatch) -> None:
    paths = {
        "/dev/video24": "/dev/video24",
        "/dev/video26": "/dev/video26",
        "/sys/class/video4linux/video24/device":
            "/devices/pci/usb1/1-2/1-2.4/1-2.4.2/1-2.4.2:1.0/video4linux/video24",
        "/sys/class/video4linux/video26/device":
            "/devices/pci/usb1/1-2/1-2.4/1-2.4.2/1-2.4.2:1.0/video4linux/video26",
    }
    monkeypatch.setattr("os.path.realpath", lambda path: paths[path])
    assert _physical_device_key("/dev/video24") == _physical_device_key("/dev/video26")
