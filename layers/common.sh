# Sourced by every recipe. A recipe fills two places, at the paths a job sees them:
#   $HOME   the job's home (/home/runner); ~/project is its checkout, so packages lie in the project where their tools look
#   the "mounts" of the environment, read-only for jobs
# Install scripts of packages are turned off: only ready-made wheels, and npm without scripts. That is no promise that no code of a
# package runs: a package manager has other ways to start some, and what does run here reaches the internet, your local network and the machine it runs on.
set -euo pipefail
# Every Python package needs a hash, and pip has none for a folder or a repository.
export PIP_ONLY_BINARY=:all: PIP_REQUIRE_HASHES=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_PROGRESS_BAR=off
# A package from a git repository would be cloned and prepared by the settings of that repository; npm 11 refuses it with EALLOWGIT.
export npm_config_allow_git=none
export npm_config_ignore_scripts=true npm_config_audit=false npm_config_fund=false npm_config_update_notifier=false
project=$HOME/project
given=/in/project  # the files of the project that the environment names in "inputs" and "reads"
tools=/opt/env     # for programs and packages that do not belong into the project

get() {  # $1 file, $2 address, $3 sha256
    curl -fsSL --retry 5 --retry-all-errors --connect-timeout 10 -o "$1" "$2"
    echo "$3  $1" | sha256sum -c --quiet -
}

fetch_node() {  # $1 version, $2 folder, $3 sha256 of node-v$1-linux-x64.tar.xz, from its SHASUMS256.txt on nodejs.org
    local work
    work=$(mktemp -d)
    get "$work/node.tar.xz" "https://nodejs.org/dist/v$1/node-v$1-linux-x64.tar.xz" "$3"
    mkdir -p "$2" && tar -xJf "$work/node.tar.xz" -C "$2" --strip-components 1
    rm -rf "$work" "$2/include" "$2/share"
}

guest_node() {  # $1 folder: the same Node as in the guest, which the jobs use
    fetch_node 24.24.0 "$1" e18f625c59096773a08eabc889e41a9b44a265478ca3ad36441b66f8216dde17
}

bring_files() {  # the given files into the project, where a package manager wants them
    mkdir -p "$project"
    cp -r "$given/." "$project/"
}

take_files_back() {  # exactly those files, and folders that only they were in: the job's checkout brings them
    (cd "$given" && find . -type f -print0) | (cd "$project" && xargs -0 -r rm -f --)
    (cd "$given" && find . -mindepth 1 -depth -type d -print0) | (cd "$project" && xargs -0 -r rmdir --ignore-fail-on-non-empty --)
}

wheels() {  # $1 python, $2 file of requirements: each is NAME==VERSION with its hashes and nothing else
    # A path, an address or an option in that file could make pip run a package's own build code, whatever is set above.
    # pip gets the very lines that were checked here, one for each package, and not the file: it takes comments and line
    # ends apart in its own way.
    local word='[A-Za-z0-9][A-Za-z0-9._-]*' other checked
    checked=$(mktemp)
    LC_ALL=C sed -E 's/\r$//; s/(^|[[:blank:]])#.*//' "$2" | sed -e ':a' -e '/\\$/{N;s/\\\n/ /;ta' -e '}' | sed '/^[[:blank:]]*$/d' >"$checked"
    other=$(LC_ALL=C grep -avE \
        "^$word(\[[A-Za-z0-9._,-]+\])?[[:blank:]]*==[[:blank:]]*[A-Za-z0-9.!+_]+[[:blank:]]*(;[][A-Za-z0-9_. '\"<>=!~(),]*)?([[:blank:]]+--hash=sha256:[0-9a-f]{64})+[[:blank:]]*\$" "$checked") || true
    [[ -z $other ]] || { echo "not NAME==VERSION with a sha256 hash: ${other:0:300}" >&2; rm "$checked"; return 1; }
    "$1" -m pip install -q --require-hashes --only-binary :all: -r "$checked" && rm "$checked"
}

libraries() {  # $1 folder, the rest programs: copies the libraries they load
    local folder=$1
    shift
    mkdir -p "$folder"
    # The C library and the loader stay the guest's own: it is the same Ubuntu.
    ldd "$@" | awk '$3 ~ /^\// { print $3 }' | sort -u | grep -vE '/(libc|libm|libdl|libpthread|librt|libresolv)\.so' \
        | xargs cp -Lt "$folder"
}

carry() {  # $1 folder, the rest programs of Ubuntu that the guest lacks: with their libraries, started by a wrapper
    local folder=$1 program name
    shift
    mkdir -p "$folder/bin" "$folder/real"
    libraries "$folder/lib" "$@"
    for program; do
        name=$(basename "$program")
        cp "$(realpath "$program")" "$folder/real/$name"
        printf '#!/bin/sh\nLD_LIBRARY_PATH=%s/lib exec %s/real/%s "$@"\n' "$folder" "$folder" "$name" >"$folder/bin/$name"
        chmod 755 "$folder/bin/$name"
    done
}

named() {  # $1 pattern: the files with such a name, each with a 0 at its end, that the entry names one by one
    # A file that only lies in a folder that it names does not count: a branch can put anything there.
    local path
    while IFS= read -r -d '' path; do
        # shellcheck disable=SC2053
        [[ ${path##*/} != $1 ]] || printf './%s\0' "$path"
    done </in/named
}

hand_over() {  # moves the home and the named folders to /out, from where the caller packs them
    rm -rf "$HOME/.npm" "$HOME/.cache/pip"
    mkdir -p /out/home /out/root
    find "$HOME" -mindepth 1 -maxdepth 1 -exec mv -t /out/home {} +
    local folder
    for folder; do
        mkdir -p "/out/root$(dirname "$folder")"
        mkdir "/out/root$folder"
        find "$folder" -mindepth 1 -maxdepth 1 -exec mv -t "/out/root$folder" {} +
    done
    du -sm /out/* | sed 's/$/ MB/'
}
