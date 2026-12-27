#!/bin/bash
# steps.sh [checks | installer | all] [folder]: checks the program, or builds the installer and puts it into the folder
# (dist/ if none is named), with the tools that are there. build.sh does both in its container; the offline environment
# calls it directly, one part in one job.
set -eu
cd "$(dirname "$(readlink -f "$0")")/.."
part=${1:-all} result=$(realpath -m "${2:-dist}") target=x86_64-pc-windows-msvc
case $part in checks | installer | all) ;; *) echo "steps.sh [checks | installer | all] [folder]" >&2; exit 2 ;; esac
step() { echo "== $* ($SECONDS s)"; "$@"; }

# The crate "windows" takes 1.9 GB to compile. Alone it needs half a minute; beside others in 2.3 GB everything crawls or ends.
if [ "$part" != installer ]; then
  step cargo fmt --all --check
  step cargo clippy --locked --all-targets -p queue-engine -p queue-core -- -D warnings
  step cargo test --locked --no-fail-fast -p queue-engine -p queue-core
  step cargo run --locked -q -p queue-core --example recorded -- core/examples/recorded.json >/dev/null
  step cargo xwin check --locked --target $target -p windows@0.62.2 -j 2
  step cargo xwin clippy --locked --workspace --target $target -- -D warnings
fi
if [ "$part" != checks ]; then
  step cargo xwin build --release --locked --target $target -p windows@0.62.2 -j 2
  export CARGO_BUILD_JOBS=${CARGO_BUILD_JOBS:-3}
  # On Linux the Tauri CLI asks for the folder of a Linux tray library whatever it packs, and stops without an answer. The
  # answer goes only into packages for Linux, so a computer without that library gets a made-up one.
  if ! pkg-config --exists ayatana-appindicator3-0.1 2>/dev/null && ! pkg-config --exists appindicator3-0.1 2>/dev/null; then
    answers=$(mktemp -d)
    trap 'rm -rf "$answers"' EXIT
    printf '#!/bin/sh\n[ "$*" = "--libs-only-L ayatana-appindicator3-0.1" ] && echo -L/usr/lib\n' >"$answers/pkg-config"
    chmod 755 "$answers/pkg-config"
    PATH=$answers:$PATH
  fi
  (cd src-tauri && step cargo tauri build --ci --runner cargo-xwin --target $target --bundles nsis -- --locked)
  mkdir -p "$result"
  rm -f "$result"/*-setup.exe "$result/SHA256SUMS"
  cp "${CARGO_TARGET_DIR:-target}/$target"/release/bundle/nsis/*-setup.exe "$result/"
  cd "$result"
  sha256sum -- *-setup.exe | tee SHA256SUMS
  ls -l -- *-setup.exe
fi
echo "== done ($SECONDS s)"
