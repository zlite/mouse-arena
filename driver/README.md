# ELP/Gearway 15aa:1555 UVC Alt 11 patch

These cameras report an MJPEG payload bandwidth comparable to uncompressed
video. The stock `uvcvideo` driver therefore selects a very large SuperSpeed
alternate setting and only a few cameras fit on a host controller.

For compressed streams from USB VID:PID `15aa:1555`, this patch caps the probe
payload at 6144 bytes per 125 us service interval. The camera descriptor maps
that value to interface alternate setting 11 (`6144 * 8000 = 49.152 MB/s`).
Uncompressed formats and every other USB device retain stock behavior.

Install the compiler once, then build as the normal user:

```bash
sudo apt install build-essential
./driver/build.sh
```

Installation and module reload need root. Close all camera applications first,
then run:

```bash
sudo ./driver/install.sh
```

Verify after starting a 1080p MJPEG stream:

```bash
echo 1024 | sudo tee /sys/module/uvcvideo/parameters/trace
# Restart the viewer, then:
sudo dmesg | grep 'Selecting alternate setting' | tail
```

With UVC tracing enabled, the selection should report alternate setting 11 and
6144 B/service-interval bandwidth. If the module is busy during installation,
reboot and the patched module under `updates/mouse-arena` will take precedence.
Rebooting restores operation if the live module reload is busy.

To restore the distribution module, run `sudo ./driver/uninstall.sh` and reboot.
