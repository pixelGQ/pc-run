#!/bin/bash
# tools.sh <command...>: runs a command in the image with the tools, in this folder, with nothing of the computer
# outside this folder and the cache. Environment: CACHE (downloads and compiled code, 3 GB), MEMORY, JOBS, IMAGE.
set -eu
here=$(dirname "$(readlink -f "$0")")
image=${IMAGE:-queue-tray-build:1} memory=${MEMORY:-2500m}
cache=${CACHE:-$HOME/.cache/queue-tray}
docker image inspect "$image" >/dev/null 2>&1 || IMAGE=$image MEMORY=$memory "$here/image.sh"
mkdir -p "$cache/home" "$cache/cargo" "$cache/xwin" "$cache/target"
# cargo-xwin fetches the C runtime and the SDK of Microsoft; using it means accepting their licence, see README.md.
exec docker run --rm --init --name "queue-tray-build-$$" --user "$(id -u):$(id -g)" \
  --memory "$memory" --memory-swap "$memory" --cpus "${JOBS:-2}" --pids-limit 1024 --cap-drop ALL --security-opt no-new-privileges \
  -v "$(dirname "$here"):/app" -v "$cache:/cache" -w /app \
  -e HOME=/cache/home -e CARGO_HOME=/cache/cargo -e CARGO_TARGET_DIR=/cache/target -e CARGO_BUILD_JOBS="${JOBS:-2}" -e CARGO_INCREMENTAL=0 \
  -e XWIN_CACHE_DIR=/cache/xwin -e XWIN_ARCH=x86_64 -e XWIN_VERSION=17 -e XWIN_SDK_VERSION=10.0.26100 -e XWIN_CRT_VERSION=14.44.17.14 \
  "$image" "$@"
