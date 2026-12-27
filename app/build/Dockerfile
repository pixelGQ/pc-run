# Tools for the Windows installer: Rust with the Windows target, clang and lld, NSIS, cargo-xwin and the Tauri CLI.
# Everything is pinned: the base image by digest, Debian by a dated snapshot, the two downloads by SHA-256.
FROM rust@sha256:bdf548b9314415469f081d13981d641e7720fb716ca288af2006993cdf8fd819

ARG SNAPSHOT=20261215T000000Z
ARG TAURI_CLI=2.13.1
ARG TAURI_CLI_SHA256=a7ce5f42f83c7c6d943b64497969a36d496ca7a10f5be1c4e231e4c29684a245
ARG CARGO_XWIN=0.25.0
ARG CARGO_XWIN_SHA256=0f09f9df77889309550cf868f38172b3adc103f6509078c1130c145fc3016a85

RUN rm -f /etc/apt/sources.list.d/* \
 && for suite in "debian trixie" "debian-security trixie-security"; do set -- $suite; \
      echo "deb [check-valid-until=no] http://snapshot.debian.org/archive/$1/$SNAPSHOT $2 main"; done >/etc/apt/sources.list \
 && apt-get -o Acquire::Retries=5 update -q \
 && apt-get -o Acquire::Retries=5 install -y -q --no-install-recommends ca-certificates curl clang lld llvm nsis python3-minimal \
 && rm -rf /var/lib/apt/lists/*

RUN set -eu; cd /tmp; \
    fetch() { curl -fsSL --retry 5 -o tool.tgz "$1"; echo "$2  tool.tgz" | sha256sum -c -; tar xzf tool.tgz -C /usr/local/cargo/bin "$3"; rm tool.tgz; }; \
    fetch "https://github.com/tauri-apps/tauri/releases/download/tauri-cli-v$TAURI_CLI/cargo-tauri-x86_64-unknown-linux-gnu.tgz" "$TAURI_CLI_SHA256" cargo-tauri; \
    fetch "https://github.com/rust-cross/cargo-xwin/releases/download/v$CARGO_XWIN/cargo-xwin-v$CARGO_XWIN.x86_64-unknown-linux-musl.tar.gz" "$CARGO_XWIN_SHA256" cargo-xwin; \
    rustup target add x86_64-pc-windows-msvc; \
    rustup component add clippy rustfmt
