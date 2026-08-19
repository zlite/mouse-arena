#!/bin/sh
set -eu

[ "$(id -u)" -eq 0 ] || { echo "Run with sudo: sudo $0" >&2; exit 1; }
kernel_release=$(uname -r)
project_dir=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
module="$project_dir/driver/uvcvideo-alt11/uvcvideo.ko"
destination="/lib/modules/$kernel_release/updates/mouse-arena/uvcvideo.ko"

[ -f "$module" ] || { echo "Build first with ./driver/build.sh" >&2; exit 1; }
if ! modinfo -F vermagic "$module" | grep -q "^$kernel_release "; then
    echo "Refusing module built for a different kernel. Re-run ./driver/build.sh" >&2
    exit 1
fi
install -D -m 0644 "$module" "$destination"
depmod -a "$kernel_release"

if lsmod | grep -q '^uvcvideo '; then
    if modprobe -r uvcvideo; then
        modprobe uvcvideo
        echo "Patched uvcvideo loaded."
    else
        echo "Installed, but uvcvideo is busy. Close camera apps or reboot." >&2
    fi
else
    modprobe uvcvideo
fi
