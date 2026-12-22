#!/bin/bash
# steps.sh [folder]: checks the program and builds the installer with the tools that are there, and puts the installer into
# the folder (dist/ if none is named). build.sh calls it in its container, the offline environment calls it directly.
set -eu
cd "$(dirname "$(readlink -f "$0")")/.."
result=$(realpath -m "${1:-dist}") target=x86_64-pc-windows-msvc
step() { echo "== $* ($SECONDS s)"; "$@"; }
step cargo fmt --all --check
step cargo clippy --locked --all-targets -p queue-core -- -D warnings
step cargo test --locked --no-fail-fast -p queue-core
step cargo xwin clippy --locked --workspace --target $target -- -D warnings
(cd src-tauri && step cargo tauri build --ci --runner cargo-xwin --target $target --bundles nsis -- --locked)
mkdir -p "$result"
rm -f "$result"/*-setup.exe "$result/SHA256SUMS"
cp "${CARGO_TARGET_DIR:-target}/$target"/release/bundle/nsis/*-setup.exe "$result/"
cd "$result"
sha256sum -- *-setup.exe | tee SHA256SUMS
ls -l -- *-setup.exe
echo "== done ($SECONDS s)"
