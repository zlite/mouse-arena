# USB Camera Wall

A low-latency 5-column viewer for up to fourteen Linux V4L2 USB cameras. It probes every
physical camera, requests its largest advertised resolution, prefers compressed
MJPEG/H.264 modes to reduce USB traffic, and reconnects automatically after a
signal loss. The grid contains only cameras connected when the viewer starts;
unused camera slots are not shown. Each feed performs reduced-resolution motion
analysis and outlines moving foreground regions covering at least 5% of the
field of view. Toolbar sliders adjust the minimum object area and pixel-change
sensitivity, require persistent motion across consecutive analysis frames, and
control how long the last detection box remains visible.

Motion reported by at least two cameras within one second starts an event under
`recordings/`. Events close after three quiet seconds. Each participating camera
gets a stream-copied MJPEG Matroska video with five seconds of compressed pre-roll.
The timestamped folder also contains `metadata.json` and timestamped bounding
boxes in `detections.jsonl`.

Capture and motion analysis retain the camera's full source resolution. Display
frames are reduced to at most 640 pixels wide before RGB conversion and transfer
to Qt, and OpenCV uses one native thread per operation because the application
already parallelizes work across cameras.

Discovery uses `/dev/v4l/by-path` first, so identical cameras with duplicate or
missing serial numbers still appear as separate devices.

## Install and run (Ubuntu/Debian)

```bash
sudo apt install python3-venv v4l-utils libgl1
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
python3 run.py
```

The user running the app must be in the `video` group. Log out and back in after:

```bash
sudo usermod -aG video "$USER"
```

## Important bandwidth note

Ten cameras at their maximum resolution can exceed a USB controller's bandwidth
even when every camera says it supports that mode. Use multiple independent USB
3 controllers (not merely multiple ports on one hub), prefer cameras with MJPEG
or H.264 output, and avoid uncompressed YUYV for high resolutions. Inspect the
USB topology with `lsusb -t`.

The app deliberately prioritizes resolution over frame rate. At the same
resolution it chooses compressed video first and requests no more than 30 fps,
preventing high-rate modes from exhausting or destabilizing a USB controller.

## ELP/Gearway 15aa:1555 bandwidth fix

This repository includes a device-scoped `uvcvideo` patch for the cameras used
with this system. See [driver/README.md](driver/README.md). It makes compressed
streams select Alt 11 (49.152 MB/s) instead of reserving uncompressed bandwidth.
