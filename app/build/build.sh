#!/bin/bash
# build.sh: checks the program and builds the installer for Windows x64 on Linux; needs only docker. The result lies in dist/.
set -eu
exec "$(dirname "$(readlink -f "$0")")/tools.sh" build/steps.sh
