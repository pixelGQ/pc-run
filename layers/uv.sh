#!/bin/bash
# Comes with pc-run, by "recipe": "uv": a Python project with a uv.lock. "inputs" names that file, "reads" its pyproject.toml and those
# of its workspace, "mounts" is ["/opt/env"]: the virtual environment is /opt/env/venv. uv only turns the lock file into a list with
# hashes, with all extras and groups, for the tests may need them; pip installs it, and the project itself is not in it.
. "$(dirname "$0")/common.sh"

python3 -m venv /tmp/uv
echo 'uv==0.14.0 --hash=sha256:db600d1278ae358b79cad74f956e1e147a9d234303dbf67c2749bb9f0446bb66' >/tmp/uv.txt
wheels /tmp/uv/bin/python /tmp/uv.txt
mapfile -d '' -t locks < <(find "$given" -name uv.lock -print0)
[[ ${#locks[@]} == 1 ]] || { echo "one uv.lock has to be among the \"inputs\", not ${#locks[@]}" >&2; exit 1; }
(
    export UV_OFFLINE=1 UV_PYTHON_DOWNLOADS=never UV_CACHE_DIR=/tmp/uv-cache
    cd "$(dirname "${locks[0]}")"
    /tmp/uv/bin/uv export --quiet --frozen --no-emit-workspace --all-extras --all-groups --no-annotate --no-header --output-file /tmp/packages.txt
)
python3 -m venv "$tools/venv"
wheels "$tools/venv/bin/python" /tmp/packages.txt
hand_over "$tools"
