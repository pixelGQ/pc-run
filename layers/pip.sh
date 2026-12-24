#!/bin/bash
# Comes with pc-run, by "recipe": "pip": a Python project whose packages stand in one or more .txt files as NAME==VERSION with sha256
# hashes. "inputs" names these files, "mounts" is ["/opt/env"]: the virtual environment is /opt/env/venv.
. "$(dirname "$0")/common.sh"

# As one list, so that pip refuses two that want different versions of a package.
while IFS= read -r -d '' list; do
    cat "$list"
    echo
done < <(find "$given" -name '*.txt' -print0 | sort -z) >/tmp/packages.txt
grep -q '[^[:space:]]' /tmp/packages.txt || { echo 'no .txt file with packages is among the "inputs"' >&2; exit 1; }
python3 -m venv "$tools/venv"
wheels "$tools/venv/bin/python" /tmp/packages.txt
hand_over "$tools"
