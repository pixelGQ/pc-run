#!/bin/bash
# Installs pc-run for this account from the folder of this file, or takes it away again: install.sh [--undo]
# Touches ~/.local/libexec/pc-run and ~/.local/bin/pc-run. A configuration in ~/.config/pc-run is only ever added, never
# changed or deleted.
set -euo pipefail
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)
program=$HOME/.local/libexec/pc-run
link=$HOME/.local/bin/pc-run
target=../libexec/pc-run/pc-run
config=$HOME/.config/pc-run
timer=$HOME/.config/systemd/user/pc-run-renew.timer  # a link that systemctl makes, when somebody turns it on
files=(agent.py host.ps1 relay.cs launch.sh layer.py door.py locks.py seed_iso.py pc-run-renew.service pc-run-renew.timer config.example.json environments.example.json LICENSE
    README.md SECURITY.md docs/{install,connect-a-project,in-your-checks,troubleshooting,reference,state,tray}.md)  # messages of pc-run name a guide, and the guides name each other
layers=(Dockerfile common.sh example.sh npm.sh pnpm.sh pip.sh uv.sh)

stop() {
    echo "install.sh: $1" >&2
    exit "${2:-1}"
}

ours() { [[ -L $link && $(readlink "$link") == "$target" ]]; }

[[ ! -L $program ]] || stop "$program is a link; nothing was changed"

if [[ $# == 1 && $1 == --undo ]]; then
    if ours; then rm "$link"; fi
    if [[ -L $timer ]]; then systemctl --user disable --now pc-run-renew.timer pc-run-renew.service || rm "$timer"; fi
    if [[ -d $program ]]; then
        # What pc-run made there itself, then the files this script brought.
        rm -rf "${program:?}/seed" "${program:?}/built" "${program:?}/__pycache__"
        for name in pc-run "${files[@]}"; do rm -f "$program/$name"; done
        for name in "${layers[@]}"; do rm -f "$program/layers/$name"; done
        for name in layers docs; do [[ ! -d $program/$name ]] || rmdir "$program/$name" 2>/dev/null || true; done
        rmdir "$program" 2>/dev/null || { echo "Not ours, so still there:" && find "$program" -mindepth 1; }
    fi
    echo "pc-run is gone from here. Your configuration stays in $config."
    echo "The PC keeps its part when 'pc-run --remove' did not run before: the virtual machine and its folder."
    exit 0
fi
[[ $# == 0 ]] || stop "usage: install.sh [--undo]" 2
if [[ -e $link || -L $link ]] && ! ours; then stop "$link is another program; nothing was changed"; fi

install -d "$program/layers" "$program/docs" "$(dirname "$link")"
for name in "${files[@]}"; do install -m 0644 "$here/$name" "$program/$name"; done
for name in "${layers[@]}"; do install -m 0644 "$here/layers/$name" "$program/layers/$name"; done
install -m 0755 "$here/pc-run" "$program/pc-run"
ln -sfn "$target" "$link"

[[ -d $config ]] || install -d -m 0700 "$config"
for name in config environments; do
    if [[ -e $config/$name.json || -L $config/$name.json ]]; then
        echo "kept: $config/$name.json"
    else
        install -m 0600 "$here/$name.example.json" "$config/$name.json"
        echo "new, to be edited: $config/$name.json"
    fi
done
echo "Installed. pc-run --check says at any time which step comes next."
