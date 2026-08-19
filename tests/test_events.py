import json
from datetime import datetime, timezone

from camera_viewer.events import EventCoordinator


def test_two_cameras_create_and_finalize_metadata_event(tmp_path) -> None:
    now = [100.0]
    wall = [datetime(2026, 8, 18, 15, 0, tzinfo=timezone.utc)]
    coordinator = EventCoordinator(
        tmp_path,
        coincidence_seconds=1.0,
        quiet_seconds=3.0,
        monotonic_clock=lambda: now[0],
        wall_clock=lambda: wall[0],
    )

    assert coordinator.observe("camera-a", [(1, 2, 3, 4)]) is None
    now[0] = 100.5
    assert coordinator.observe("camera-b", [(5, 6, 7, 8)]) == "started"
    assert coordinator.active is not None
    assert coordinator.active.directory.name.endswith(".inprogress")
    coordinator.register_video("camera-a", "camera-01.mkv")

    now[0] = 104.0
    wall[0] = datetime(2026, 8, 18, 15, 4, tzinfo=timezone.utc)
    completed = coordinator.poll()

    assert completed is not None
    assert not completed.name.endswith(".inprogress")
    metadata = json.loads((completed / "metadata.json").read_text())
    assert metadata["status"] == "complete"
    assert metadata["video_status"] == "complete"
    assert metadata["video_files"] == {"camera-a": "camera-01.mkv"}
    assert metadata["trigger_cameras"] == ["camera-a", "camera-b"]
    assert metadata["participating_cameras"] == ["camera-a", "camera-b"]
    assert len((completed / "detections.jsonl").read_text().splitlines()) == 2


def test_detections_outside_coincidence_window_do_not_start_event(tmp_path) -> None:
    now = [10.0]
    coordinator = EventCoordinator(tmp_path, monotonic_clock=lambda: now[0])
    coordinator.observe("camera-a", [(1, 2, 3, 4)])
    now[0] = 11.1

    assert coordinator.observe("camera-b", [(1, 2, 3, 4)]) is None
    assert coordinator.active is None
