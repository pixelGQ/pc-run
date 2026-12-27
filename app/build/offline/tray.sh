#!/bin/bash
# Recipe of the environment "tray": everything that builds the Windows installer without a network. It only downloads and
# unpacks; nothing is compiled here. Needs /opt/env and /usr/share/nsis as mounts, see environment.json.
. "$(dirname "$0")/common.sh"
recipe=$(dirname "$(readlink -f "$0")") kept=/in/kept
bash "$recipe/tray-fetch.sh" /in/project/Cargo.lock "$kept"

system=/tmp/system sysroot=/opt/env/sysroot xwin=$HOME/.cache/cargo-xwin/xwin/dl
nsis=$HOME/.cache/tauri/NSIS-plugins
mkdir -p /opt/env/{rust,bin,lib,vendor} "$system" "$sysroot" "$xwin" "$nsis" "$HOME/.cargo"
grep -v '^#' "$recipe/tray-files.txt" | while read -r sum place _; do
    file=$kept/$sum name=${place#*/}
    case $place in
    rust/*) tar -xJf "$file" -C /opt/env/rust --strip-components 2 --exclude '*/share/*' ;;
    bin/*) tar -xzf "$file" -C /opt/env/bin --no-same-owner "$name" ;;
    nsis/*) unzip -q "$file" -d "$nsis/$name" ;;
    deb/*) dpkg-deb -x "$file" "$system" ;;
    sysroot/*) dpkg-deb -x "$file" "$sysroot" ;;
    xwin/*) mkdir -p "$xwin/$(dirname "$name")" && cp "$file" "$xwin/$name" ;;
    *) echo "no rule for $place" >&2; exit 1 ;;
    esac
done
# cargo-xwin starts at Microsoft's list of the day; this one names the list that is pinned here.
list=$(cd "$xwin" && ls pkg_manifest_*.vsman) list=${list#pkg_manifest_}
printf '{"channelItems":[{"id":"pinned","type":"Manifest","payloads":[{"fileName":"VisualStudio.vsman","sha256":"%s","url":"https://pinned.invalid/"}]}]}\n' \
    "${list%.vsman}" >"$xwin/manifest_17.json"

# clang finds its headers beside itself; NSIS only at Ubuntu's own path. Their libraries come from LD_LIBRARY_PATH.
llvm=$system/usr/lib/llvm-18
mkdir -p /opt/env/llvm/{bin,lib} /out/root/usr/share
for tool in clang clang-cpp lld lld-link ld.lld llvm-ar llvm-lib llvm-ranlib llvm-dlltool llvm-rc llvm-nm llvm-objcopy; do
    cp -a "$llvm/bin/$tool" /opt/env/llvm/bin/
done
ln -s clang /opt/env/llvm/bin/clang-cl
cp -a "$llvm/lib/clang" /opt/env/llvm/lib/
cp -a "$system/usr/share/nsis" /out/root/usr/share/
cp -L "$system/usr/bin/makensis" /opt/env/bin/
cp -a "$system"/usr/lib/x86_64-linux-gnu/*.so* /opt/env/lib/
rm /opt/env/lib/lib{clang-cpp,LLVM}*  # links to the two libraries that Ubuntu keeps beside clang
cp -L "$llvm"/lib/lib{clang-cpp,LLVM}.so.18.1 /opt/env/lib/

# Build scripts and macros of the crates are programs for this Linux: clang links them against the libraries of the sysroot.
[ -e "$sysroot/lib" ] || ln -s usr/lib "$sysroot/lib"
[ -e "$sysroot/lib64" ] || ln -s usr/lib64 "$sysroot/lib64"
rm -rf "$sysroot/usr/share" "$sysroot"/usr/lib/gcc/x86_64-linux-gnu/13/lib*san.a
printf '#!/bin/sh\nexec /opt/env/llvm/bin/clang --sysroot=%s -fuse-ld=lld "$@"\n' "$sysroot" >/opt/env/bin/cc
chmod 755 /opt/env/bin/cc

# The crates of Cargo.lock as a vendor folder. cargo compares the sum of each with the lock file.
python3 -I - /in/project/Cargo.lock "$kept" /opt/env/vendor <<'PY'
import json, pathlib, sys, tarfile, tomllib
lock, kept, vendor = map(pathlib.Path, sys.argv[1:])
for package in tomllib.loads(lock.read_text())["package"]:
    if "source" not in package:
        continue
    name = "%(name)s-%(version)s" % package
    with tarfile.open(kept / package["checksum"]) as crate:
        crate.extractall(vendor, filter="data")
    (vendor / name / ".cargo-checksum.json").write_text(json.dumps({"files": {}, "package": package["checksum"]}))
PY
cat >"$HOME/.cargo/config.toml" <<'TOML'
[source.crates-io]
replace-with = "vendored"
[source.vendored]
directory = "/opt/env/vendor"
[net]
offline = true
TOML

# A missing part shows here and not on the PC.
export PATH=/opt/env/bin:/opt/env/rust/bin:/opt/env/llvm/bin:$PATH LD_LIBRARY_PATH=/opt/env/lib NSISDIR=/out/root/usr/share/nsis
for tool in "rustc -V" "cargo -V" "cargo-tauri -V" "cargo-xwin -V" "clang --version" "lld-link --version" "llvm-rc -h" "llvm-ar --version" "makensis -VERSION"; do
    if ! said=$($tool 2>&1 </dev/null); then echo "$tool: $said" >&2; exit 1; fi
    echo "$tool: ${said%%$'\n'*}"
done
# Microsoft's packages are unpacked here once, which takes minutes, and not in every job. The versions are those of environment.json.
SECONDS=0
XWIN_ARCH=x86_64 XWIN_VERSION=17 XWIN_SDK_VERSION=10.0.26100 XWIN_CRT_VERSION=14.44.17.14 XWIN_HTTP_RETRIES=0 cargo xwin cache xwin
[ -f "$HOME/.cache/cargo-xwin/xwin/DONE" ] && [ ! -e "$xwin" ]
echo "xwin unpacked in $SECONDS s: $(du -sm "$HOME/.cache/cargo-xwin" | cut -f1) MB"
rm -r "$system" "$kept"
hand_over /opt/env
