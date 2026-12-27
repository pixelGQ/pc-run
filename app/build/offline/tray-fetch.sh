#!/bin/bash
# tray-fetch.sh <Cargo.lock> <folder>: downloads what the offline build needs and nothing more: one file after the other, each
# under its SHA-256. What the folder already holds stays, so a stopped download goes on where it was.
set -euo pipefail
here=$(dirname "$(readlink -f "$0")") lock=$(readlink -f "$1") folder=$2
mkdir -p "$folder" && cd "$folder"

wanted() {  # sum and address of every file; a "+" in a crate's version is written as %2B in its address
    awk '!/^#/ { print $1, $3 }' "$here/tray-files.txt"
    awk -F'"' '/^name = /{ name = $2 } /^version = "/{ version = $2 } /^checksum = /{ sum = $2; file = name "-" version ".crate"
        gsub(/\+/, "%2B", file); print sum, "https://static.crates.io/crates/" name "/" file }' "$lock"
}

missing=$(wanted | sort -u | while read -r sum address; do [ -f "$sum" ] || echo "$sum $address"; done)
echo "here: $(find . -maxdepth 1 -type f ! -name '*.part' | wc -l) files, $(du -sm . | cut -f1) MB; to download: $(grep -c . <<<"$missing" || true) files"
if [ -n "$missing" ]; then
    # One curl for all of them keeps its connections. A file that fails does not stop the others; it is missing below.
    awk '{ printf "url = \"%s\"\noutput = \"%s.part\"\n", $2, $1 }' <<<"$missing" \
        | curl -fsSL --retry 5 --retry-all-errors --connect-timeout 20 -K - || true
    bad=0
    while read -r sum address; do
        if [ -f "$sum.part" ] && echo "$sum  $sum.part" | sha256sum -c --quiet - 2>/dev/null; then mv "$sum.part" "$sum"
        else rm -f "$sum.part"; echo "not downloaded, or not the pinned file: $address" >&2; bad=1; fi
    done <<<"$missing"
    [ $bad = 0 ] || exit 1
fi
echo "complete: $(du -sm . | cut -f1) MB in $(readlink -f .)"
