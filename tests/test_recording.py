import io

import cv2
import numpy as np
import av

from camera_viewer.recording import CompressedFrame, MjpegRecorder, PacketRing


def test_packet_ring_is_bounded_by_time_and_bytes() -> None:
    ring = PacketRing(seconds=2.0, maximum_bytes=8)
    ring.append(CompressedFrame(0.0, b"aaaa"))
    ring.append(CompressedFrame(1.0, b"bbbb"))
    ring.append(CompressedFrame(2.5, b"cccc"))

    assert ring.snapshot() == [CompressedFrame(1.0, b"bbbb"), CompressedFrame(2.5, b"cccc")]
    assert ring.total_bytes == 8


def test_mjpeg_recorder_stream_copies_playable_frames(tmp_path) -> None:
    path = tmp_path / "camera.mkv"
    encoded_frames = []
    for index in range(3):
        image = np.full((48, 64, 3), index * 80, dtype=np.uint8)
        ok, encoded = cv2.imencode(".jpg", image)
        assert ok
        encoded_frames.append(encoded.tobytes())
    with av.open(io.BytesIO(b"".join(encoded_frames)), format="mjpeg") as source:
        recorder = MjpegRecorder(path, source.streams.video[0], 10.0)
        for index, encoded in enumerate(encoded_frames):
            recorder.write(CompressedFrame(index / 10, encoded))
        recorder.close()

    with av.open(str(path)) as container:
        frames = list(container.decode(video=0))
    assert len(frames) == 3
    assert frames[0].width == 64
    assert frames[0].height == 48
