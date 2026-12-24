#!/bin/bash
# Example of a recipe of your own: a Node project with a package-lock.json, as npm.sh beside it does it too. Copy one of them to
# ~/.config/pc-run/layers/<environment>.sh and change it; the files it reads from /in/project are the "inputs" and "reads" of the environment.
. "$(dirname "$0")/common.sh"

fetch_node 24.24.0 /tmp/node e18f625c59096773a08eabc889e41a9b44a265478ca3ad36441b66f8216dde17  # as in the guest, whose own Node the jobs use
export PATH=/tmp/node/bin:$PATH
mkdir -p "$project"
cp /in/project/package.json /in/project/package-lock.json "$project/"
cd "$project"
npm ci --loglevel=error
rm package.json package-lock.json  # the job's checkout brings them
cd /

# Folders outside the home are named here and in the "mounts" of the environment, as: hand_over /opt/env
hand_over
