#!/bin/bash
# pictures.sh <folder>: pictures of the page in all states, light and dark, in both languages.
# BROWSER: a headless Chromium that takes --screenshot; SCENES: the output of the example `scenes`, made anew without it,
# or of `recorded`, which shows recorded answers of real sources; HEIGHT: that of a picture.
set -eu
here=$(dirname "$(readlink -f "$0")")
out=${1:?folder for the pictures}; mkdir -p "$out"; out=$(readlink -f "$out")
work=$(mktemp -d); trap 'rm -rf "$work"' EXIT
if [ -n "${SCENES-}" ]; then cp "$SCENES" "$work/scenes.json"
else "$here/tools.sh" cargo run -q --locked -p queue-core --example scenes >"$work/scenes.json"; fi
python3 "$here/preview.py" "$work/scenes.json" "$work/pages"
for language in ru en; do for theme in light dark; do
  TZ=UTC ${WRAP-} "${BROWSER:-chromium}" --no-sandbox --hide-scrollbars --allow-file-access-from-files --force-device-scale-factor=1.5 \
    --window-size=1620,${HEIGHT:-2150} --virtual-time-budget=4000 --screenshot="$out/$language-$theme.png" \
    "file://$work/pages/sheet-$language-$theme.html" 2>/dev/null
done; done
ls "$out"
