#!/bin/sh
set -eu

[ "$(id -u)" -eq 0 ] || { echo "Run with sudo: sudo $0" >&2; exit 1; }
kernel_release=$(uname -r)
destination="/lib/modules/$kernel_release/updates/mouse-arena/uvcvideo.ko"

if [ -f "$destination" ]; then
    rm -f "$destination"
    depmod -a "$kernel_release"
fi
echo "Patched module removed. Reboot to load the distribution driver."

