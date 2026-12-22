#!/bin/bash
# steps.sh [checks | installer | all] [folder]: checks the program, or builds the installer and puts it into the folder
# (dist/ if none is named), with the tools that are there. build.sh does both in its container; the offline environment
# calls it directly, one part in one job.
set -eu
cd "$(dirname "$(readlink -f "$0")")/.."
part=${1:-all} result=$(realpath -m "${2:-dist}") target=x86_64-pc-windows-msvc
case $part in checks | installer | all) ;; *) echo "steps.sh [checks | installer | all] [folder]" >&2; exit 2 ;; esac
step() { echo "== $* ($SECONDS s)"; "$@"; }

if [ "$part" != installer ]; then
  step cargo fmt --all --check
  step cargo clippy --locked --all-targets -p queue-core -- -D warnings
  step cargo test --locked --no-fail-fast -p queue-core
  step cargo xwin clippy --locked --workspace --target $target -- -D warnings
fi
if [ "$part" != checks ]; then
  (cd src-tauri && step cargo tauri build --ci --runner cargo-xwin --target $target --bundles nsis -- --locked)
  mkdir -p "$result"
  rm -f "$result"/*-setup.exe "$result/SHA256SUMS"
  cp "${CARGO_TARGET_DIR:-target}/$target"/release/bundle/nsis/*-setup.exe "$result/"
  cd "$result"
  sha256sum -- *-setup.exe | tee SHA256SUMS
  ls -l -- *-setup.exe
fi
echo "== done ($SECONDS s)"
