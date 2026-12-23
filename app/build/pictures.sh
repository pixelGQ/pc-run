#!/bin/bash
# pictures.sh <folder> [state ...]: pictures of the page in all states or in these, light and dark, in both languages.
# BROWSER: a headless Chromium that takes --screenshot; SCENES: the output of the example `scenes`, made anew without it,
# or of `recorded`, which shows recorded answers of real sources.
set -eu
here=$(dirname "$(readlink -f "$0")")
out=${1:?folder for the pictures}; mkdir -p "$out"; out=$(readlink -f "$out"); shift
work=$(mktemp -d); trap 'rm -rf "$work"' EXIT
if [ -n "${SCENES-}" ]; then cp "$SCENES" "$work/scenes.json"
else "$here/tools.sh" cargo run -q --locked -p queue-core --example scenes >"$work/scenes.json"; fi
python3 "$here/preview.py" "$work/scenes.json" "$work/pages" "$@"
browser() {
  TZ=UTC ${WRAP-} "${BROWSER:-chromium}" --no-sandbox --hide-scrollbars --allow-file-access-from-files --force-device-scale-factor=1.5 \
    --virtual-time-budget=4000 "$@" 2>/dev/null
}
for language in ru en; do for theme in light dark; do
  page=$work/pages/sheet-$language-$theme.html
  width=$(sed -n '1s/.*data-width="\([0-9]*\)".*/\1/p' "$page")
  # The first look tells how high the sheet is, the second takes the picture.
  height=$(browser --window-size="$width,900" --dump-dom "file://$page" | sed -n 's/.*data-height="\([0-9]*\)".*/\1/p' | head -n 1)
  browser --window-size="$width,$height" --screenshot="$out/$language-$theme.png" "file://$page"
done; done
ls "$out"
