#!/bin/bash
# image.sh: builds the image with the tools (once; build.sh calls it when the image is missing).
set -eu
here=$(dirname "$(readlink -f "$0")")
# The classic builder, because only it keeps to a memory limit.
exec env DOCKER_BUILDKIT=0 docker build --memory "${MEMORY:-2500m}" --memory-swap "${MEMORY:-2500m}" --rm --force-rm \
  -t "${IMAGE:-queue-tray-build:1}" "$here"
