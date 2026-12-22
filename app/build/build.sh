#!/bin/bash
# build.sh: tests the core and builds the installer for Windows x64 on Linux; needs only docker. The result lies in dist/.
set -eu
cd "$(dirname "$(readlink -f "$0")")/.."
build/tools.sh bash -euc '
  cargo test --locked --no-fail-fast -p queue-core
  cd src-tauri
  cargo tauri build --ci --runner cargo-xwin --target x86_64-pc-windows-msvc --bundles nsis -- --locked
'
cache=${CACHE:-$HOME/.cache/queue-tray}
mkdir -p dist
rm -f dist/*-setup.exe dist/SHA256SUMS
cp "$cache"/target/x86_64-pc-windows-msvc/release/bundle/nsis/*-setup.exe dist/
cd dist
sha256sum -- *-setup.exe | tee SHA256SUMS
