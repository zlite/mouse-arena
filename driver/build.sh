#!/bin/sh
set -eu

kernel_release=$(uname -r)
project_dir=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
source_dir="$project_dir/driver/uvcvideo-alt11"

command -v make >/dev/null 2>&1 || {
    echo "Missing build tools. Run: sudo apt install build-essential" >&2
    exit 1
}

if [ ! -f "$source_dir/uvc_video.c" ]; then
    echo "Missing extracted uvcvideo source in $source_dir" >&2
    exit 1
fi

make -C "/lib/modules/$kernel_release/build" M="$source_dir" clean
make -C "/lib/modules/$kernel_release/build" M="$source_dir" modules
modinfo "$source_dir/uvcvideo.ko" | sed -n '1,12p'
