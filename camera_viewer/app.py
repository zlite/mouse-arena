from __future__ import annotations

import sys
import threading
import time
from pathlib import Path

import av
import cv2
from PySide6.QtCore import QObject, QRunnable, QThreadPool, QTimer, Qt, Signal, Slot
from PySide6.QtGui import QCloseEvent, QImage, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QGridLayout,
    QLabel,
    QMainWindow,
    QSizePolicy,
    QSlider,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from .events import EventCoordinator
from .motion import MotionDetector
from .recording import CompressedFrame, MjpegRecorder, PacketRing
from .v4l2 import CameraDevice, choose_best_mode, discover_cameras

# Camera workers already provide camera-level parallelism. Letting every OpenCV
# operation fan out across all CPU cores causes severe oversubscription.
cv2.setNumThreads(1)

MAX_CAMERAS = 14
GRID_COLUMNS = 5
TARGET_CAPTURE_FPS = 30.0
PREVIEW_MAX_WIDTH = 640
DEFAULT_MOTION_AREA_PERCENT = 5
DEFAULT_MOTION_VARIANCE_THRESHOLD = 24
DEFAULT_MOTION_PERSISTENCE = 2
DEFAULT_BOX_HOLD_TENTHS = 5
RECORDING_PRE_ROLL_SECONDS = 5.0
RECORDING_RING_MAX_BYTES = 128 * 1024 * 1024


class WorkerSignals(QObject):
    frame = Signal(int, QImage, float, int, int)
    status = Signal(int, str)
    motion = Signal(int, object)


class CaptureWorker(QRunnable):
    def __init__(
        self,
        index: int,
        device: CameraDevice,
        signals: WorkerSignals,
        motion_area_percent: int,
        motion_variance_threshold: int,
        motion_persistence: int,
        box_hold_tenths: int,
    ) -> None:
        super().__init__()
        self.index, self.device, self.signals = index, device, signals
        self.running = True
        self.motion = MotionDetector(
            minimum_area_ratio=motion_area_percent / 100.0,
            variance_threshold=motion_variance_threshold,
            persistence_samples=motion_persistence,
            box_hold_seconds=box_hold_tenths / 10.0,
        )
        self.ring = PacketRing(RECORDING_PRE_ROLL_SECONDS, RECORDING_RING_MAX_BYTES)
        self.command_lock = threading.Lock()
        self.pending_start: tuple[str, Path, str] | None = None
        self.pending_stop: str | None = None
        self.recorder: MjpegRecorder | None = None
        self.recording_event_id: str | None = None

    def set_motion_area_percent(self, percent: int) -> None:
        self.motion.set_minimum_area_percent(percent)

    def set_motion_variance_threshold(self, threshold: int) -> None:
        self.motion.set_variance_threshold(threshold)

    def set_motion_persistence(self, samples: int) -> None:
        self.motion.set_persistence_samples(samples)

    def set_box_hold_tenths(self, tenths: int) -> None:
        self.motion.set_box_hold_seconds(tenths / 10.0)

    def start_recording(self, event_id: str, directory: Path, filename: str) -> None:
        with self.command_lock:
            self.pending_start = event_id, directory, filename

    def stop_recording(self, event_id: str) -> None:
        with self.command_lock:
            self.pending_stop = event_id

    @Slot()
    def run(self) -> None:
        while self.running:
            try:
                self._run_compressed_session()
            except Exception as error:
                self._close_recorder()
                self.signals.status.emit(self.index, f"Capture error — retrying: {error}")
            if self.running:
                time.sleep(2)
        self._close_recorder()

    def _run_compressed_session(self) -> None:
        modes = [mode for mode in self.device.modes if mode.pixel_format in {"MJPG", "JPEG"}]
        mode = choose_best_mode(modes, TARGET_CAPTURE_FPS)
        if mode is None:
            raise RuntimeError("camera has no recordable MJPEG mode")
        requested_fps = min(mode.fps, TARGET_CAPTURE_FPS)
        options = {
            "input_format": "mjpeg",
            "video_size": f"{mode.width}x{mode.height}",
            "framerate": f"{requested_fps:g}",
        }
        with av.open(self.device.path, mode="r", format="video4linux2", options=options) as container:
            stream = container.streams.video[0]
            stream.codec_context.thread_count = 1
            self.signals.status.emit(self.index, f"{mode.width}×{mode.height} @ {requested_fps:.1f} fps")
            last, frames = time.monotonic(), 0
            measured_fps = 0.0
            frame_interval = 1.0 / requested_fps
            next_frame_at = 0.0
            for packet in container.demux(stream):
                if not self.running:
                    break
                if packet.size <= 0:
                    continue
                captured_at = time.monotonic()
                # Some UVC/FFmpeg combinations ignore the requested frame rate
                # and deliver the fastest mode. Drop excess compressed packets
                # before any copy, decode, motion, or recording work.
                if next_frame_at == 0.0:
                    next_frame_at = captured_at
                if captured_at < next_frame_at:
                    continue
                next_frame_at += frame_interval
                if captured_at - next_frame_at > frame_interval:
                    next_frame_at = captured_at + frame_interval
                compressed = CompressedFrame(captured_at, bytes(packet))
                self._process_recording_commands(stream, requested_fps)
                self.ring.append(compressed)
                if self.recorder is not None:
                    self.recorder.write(compressed)
                decoded = packet.decode()
                if not decoded:
                    continue
                frame = decoded[0].to_ndarray(format="bgr24")
                frames += 1
                if captured_at - last >= 1:
                    measured_fps, frames, last = frames / (captured_at - last), 0, captured_at
                self._process_frame(frame, measured_fps)

    def _process_frame(self, frame, fps: float) -> None:
        for x, y, width, height in self.motion.detect(frame):
            cv2.rectangle(frame, (x, y), (x + width, y + height), (0, 255, 0), 3)
        if self.motion.frame_number % self.motion.frame_stride == 0:
            self.signals.motion.emit(self.index, list(self.motion.boxes))
        source_height, source_width = frame.shape[:2]
        if source_width > PREVIEW_MAX_WIDTH:
            preview_height = round(source_height * PREVIEW_MAX_WIDTH / source_width)
            frame = cv2.resize(frame, (PREVIEW_MAX_WIDTH, preview_height), interpolation=cv2.INTER_LINEAR)
        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        height, width, channels = rgb.shape
        image = QImage(rgb.data, width, height, channels * width, QImage.Format.Format_RGB888).copy()
        self.signals.frame.emit(self.index, image, fps, source_width, source_height)

    def _process_recording_commands(self, stream: av.VideoStream, fps: float) -> None:
        with self.command_lock:
            pending_start, self.pending_start = self.pending_start, None
            pending_stop, self.pending_stop = self.pending_stop, None
        if pending_stop == self.recording_event_id:
            self._close_recorder()
        if pending_start is not None:
            event_id, directory, filename = pending_start
            if self.recording_event_id != event_id:
                self._close_recorder()
                self.recorder = MjpegRecorder(directory / filename, stream, fps)
                self.recording_event_id = event_id
                for buffered in self.ring.snapshot():
                    self.recorder.write(buffered)

    def _close_recorder(self) -> None:
        if self.recorder is not None:
            self.recorder.close()
            self.recorder = None
        self.recording_event_id = None


class CameraTile(QWidget):
    def __init__(self, title: str) -> None:
        super().__init__()
        self.image: QImage | None = None
        self.source_width = 0
        self.source_height = 0
        self.title = QLabel(title)
        self.title.setStyleSheet("font-weight: 600; color: #e8e8e8")
        self.video = QLabel("Connecting…")
        self.video.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.video.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self.video.setMinimumSize(160, 90)
        self.video.setStyleSheet("background: #090909; color: #888")
        self.status = QLabel("Probing best mode…")
        self.status.setStyleSheet("color: #aaa")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(3, 3, 3, 3)
        layout.setSpacing(3)
        layout.addWidget(self.title)
        layout.addWidget(self.video, 1)
        layout.addWidget(self.status)

    def show_frame(self, image: QImage, fps: float, source_width: int = 0, source_height: int = 0) -> None:
        self.image = image
        if source_width and source_height:
            self.source_width, self.source_height = source_width, source_height
        pixmap = QPixmap.fromImage(image).scaled(
            self.video.size(), Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.FastTransformation
        )
        self.video.setPixmap(pixmap)
        if fps:
            self.status.setText(f"{self.source_width}×{self.source_height} · {fps:.1f} fps")

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if self.image is not None:
            self.show_frame(self.image, 0)


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("USB Camera Wall")
        self.resize(1600, 1000)
        self.setStyleSheet("QMainWindow, QWidget { background: #181818; color: white; }")
        self.pool = QThreadPool.globalInstance()
        self.pool.setMaxThreadCount(MAX_CAMERAS)
        self.signals = WorkerSignals()
        self.signals.frame.connect(self.on_frame)
        self.signals.status.connect(self.on_status)
        self.signals.motion.connect(self.on_motion)
        self.workers: list[CaptureWorker] = []
        self.tiles: list[CameraTile] = []
        self.motion_area_percent = DEFAULT_MOTION_AREA_PERCENT
        self.motion_variance_threshold = DEFAULT_MOTION_VARIANCE_THRESHOLD
        self.motion_persistence = DEFAULT_MOTION_PERSISTENCE
        self.box_hold_tenths = DEFAULT_BOX_HOLD_TENTHS
        self.events = EventCoordinator(Path.cwd() / "recordings")
        self.camera_ids: list[str] = []
        self.recording_workers: set[int] = set()
        self._add_motion_controls()
        root = QWidget()
        self.grid = QGridLayout(root)
        self.grid.setContentsMargins(4, 4, 4, 4)
        self.grid.setSpacing(4)
        self.setCentralWidget(root)
        self.event_timer = QTimer(self)
        self.event_timer.setInterval(100)
        self.event_timer.timeout.connect(self.poll_events)
        self.event_timer.start()
        QTimer.singleShot(0, self.start_cameras)

    def _add_motion_controls(self) -> None:
        toolbar = QToolBar("Motion detection")
        toolbar.setMovable(False)
        self.addToolBar(toolbar)

        self.area_label = QLabel()
        toolbar.addWidget(self.area_label)
        area_slider = QSlider(Qt.Orientation.Horizontal)
        area_slider.setRange(1, 25)
        area_slider.setValue(self.motion_area_percent)
        area_slider.setFixedWidth(180)
        area_slider.setToolTip("Minimum moving-object bounding-box area as a percentage of the field of view")
        area_slider.valueChanged.connect(self.set_motion_area_percent)
        toolbar.addWidget(area_slider)

        toolbar.addSeparator()
        self.sensitivity_label = QLabel()
        toolbar.addWidget(self.sensitivity_label)
        sensitivity_slider = QSlider(Qt.Orientation.Horizontal)
        sensitivity_slider.setRange(4, 64)
        sensitivity_slider.setValue(self.motion_variance_threshold)
        sensitivity_slider.setFixedWidth(180)
        sensitivity_slider.setToolTip("Lower values detect smaller pixel changes; higher values reject image noise")
        sensitivity_slider.valueChanged.connect(self.set_motion_variance_threshold)
        toolbar.addWidget(sensitivity_slider)

        toolbar.addSeparator()
        self.persistence_label = QLabel()
        toolbar.addWidget(self.persistence_label)
        persistence_slider = QSlider(Qt.Orientation.Horizontal)
        persistence_slider.setRange(1, 10)
        persistence_slider.setValue(self.motion_persistence)
        persistence_slider.setFixedWidth(140)
        persistence_slider.setToolTip("Consecutive analysis frames required before motion is declared")
        persistence_slider.valueChanged.connect(self.set_motion_persistence)
        toolbar.addWidget(persistence_slider)

        toolbar.addSeparator()
        self.hold_label = QLabel()
        toolbar.addWidget(self.hold_label)
        hold_slider = QSlider(Qt.Orientation.Horizontal)
        hold_slider.setRange(0, 20)
        hold_slider.setValue(self.box_hold_tenths)
        hold_slider.setFixedWidth(140)
        hold_slider.setToolTip("Seconds to keep the last motion box visible after motion ends")
        hold_slider.valueChanged.connect(self.set_box_hold_tenths)
        toolbar.addWidget(hold_slider)

        toolbar.addSeparator()
        self.event_label = QLabel("Event: waiting for two cameras")
        self.event_label.setStyleSheet("color: #aaa; padding-left: 8px")
        toolbar.addWidget(self.event_label)

        self._update_motion_labels()

    def _update_motion_labels(self) -> None:
        self.area_label.setText(f"Minimum area: {self.motion_area_percent}%  ")
        self.sensitivity_label.setText(f"Pixel threshold: {self.motion_variance_threshold}  ")
        self.persistence_label.setText(f"Persistence: {self.motion_persistence}  ")
        self.hold_label.setText(f"Box hold: {self.box_hold_tenths / 10:.1f}s  ")

    @Slot(int)
    def set_motion_area_percent(self, percent: int) -> None:
        self.motion_area_percent = percent
        self._update_motion_labels()
        for worker in self.workers:
            worker.set_motion_area_percent(percent)

    @Slot(int)
    def set_motion_variance_threshold(self, threshold: int) -> None:
        self.motion_variance_threshold = threshold
        self._update_motion_labels()
        for worker in self.workers:
            worker.set_motion_variance_threshold(threshold)

    @Slot(int)
    def set_motion_persistence(self, samples: int) -> None:
        self.motion_persistence = samples
        self._update_motion_labels()
        for worker in self.workers:
            worker.set_motion_persistence(samples)

    @Slot(int)
    def set_box_hold_tenths(self, tenths: int) -> None:
        self.box_hold_tenths = tenths
        self._update_motion_labels()
        for worker in self.workers:
            worker.set_box_hold_tenths(tenths)

    def start_cameras(self) -> None:
        devices = discover_cameras(MAX_CAMERAS)
        self.camera_ids = [device.name for device in devices]
        for index, device in enumerate(devices):
            tile = CameraTile(device.name)
            self.tiles.append(tile)
            self.grid.addWidget(tile, index // GRID_COLUMNS, index % GRID_COLUMNS)
            worker = CaptureWorker(
                index,
                device,
                self.signals,
                self.motion_area_percent,
                self.motion_variance_threshold,
                self.motion_persistence,
                self.box_hold_tenths,
            )
            self.workers.append(worker)
            self.pool.start(worker)
        self.statusBar().showMessage(f"Detected {len(devices)} cameras")

    @Slot(int, QImage, float, int, int)
    def on_frame(self, index: int, image: QImage, fps: float, source_width: int, source_height: int) -> None:
        self.tiles[index].show_frame(image, fps, source_width, source_height)

    @Slot(int, str)
    def on_status(self, index: int, text: str) -> None:
        self.tiles[index].status.setText(text)

    @Slot(int, object)
    def on_motion(self, index: int, boxes: list[tuple[int, int, int, int]]) -> None:
        if index >= len(self.camera_ids):
            return
        change = self.events.observe(self.camera_ids[index], boxes)
        if self.events.active is not None:
            for camera in self.events.active.participating_cameras:
                camera_index = self.camera_ids.index(camera)
                if camera_index in self.recording_workers:
                    continue
                filename = f"camera-{camera_index + 1:02d}.mkv"
                self.workers[camera_index].start_recording(
                    self.events.active.event_id,
                    self.events.active.directory,
                    filename,
                )
                self.events.register_video(camera, filename)
                self.recording_workers.add(camera_index)
        if change == "started" and self.events.active is not None:
            self.event_label.setText(
                f"Recording event: {len(self.events.active.participating_cameras)} cameras"
            )
            self.event_label.setStyleSheet("color: #ff6868; font-weight: 600; padding-left: 8px")
        elif self.events.active is not None:
            self.event_label.setText(
                f"Recording event: {len(self.events.active.participating_cameras)} cameras"
            )

    @Slot()
    def poll_events(self) -> None:
        if not self.events.ready_to_finish() or self.events.active is None:
            return
        event_id = self.events.active.event_id
        for index in self.recording_workers:
            self.workers[index].stop_recording(event_id)
        completed = self.events.finish()
        self.recording_workers.clear()
        if completed is not None:
            self.event_label.setText(f"Event saved: {completed.name}")
            self.event_label.setStyleSheet("color: #8bd98b; padding-left: 8px")

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        for worker in self.workers:
            worker.running = False
        self.pool.waitForDone(3000)
        self.events.close()
        event.accept()


def main() -> int:
    app = QApplication(sys.argv)
    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
