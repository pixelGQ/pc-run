#!/bin/bash
# Comes with pc-run, by "recipe": "pnpm": a project with a pnpm-lock.yaml. "inputs" names that file and the folder patches if there
# is one, "reads" pnpm-workspace.yaml, package.json and those of the workspace, "mounts" is ["/opt/env"]: pnpm itself lies there.
. "$(dirname "$0")/common.sh"

version=10.34.10 sum=e1e379211d52c551571212c14ec5def5de6634ca3833e522088ae0ef9b796bc9  # of the .tgz of the registry
mapfile -d '' -t locks < <(named pnpm-lock.yaml)
[[ ${#locks[@]} != 0 ]] || { echo 'no pnpm-lock.yaml is among the "inputs"' >&2; exit 1; }
guest_node /tmp/node
# The second one keeps pnpm from fetching the version that "packageManager" names; the environment sets it for the jobs too.
export PATH=$tools/bin:/tmp/node/bin:$PATH npm_config_manage_package_manager_versions=false CI=true

get /tmp/pnpm.tgz "https://registry.npmjs.org/pnpm/-/pnpm-$version.tgz" "$sum"
mkdir -p "$tools/bin" "$tools/pnpm"
tar -xzf /tmp/pnpm.tgz -C "$tools/pnpm" --strip-components 1
printf '#!/bin/sh\nexec node %s/pnpm/bin/pnpm.cjs "$@"\n' "$tools" >"$tools/bin/pnpm"
chmod 755 "$tools/bin/pnpm"

bring_files
mapfile -d '' -t hooks < <(named .pnpmfile.cjs)
for lock in "${locks[@]}"; do
    grep -q "^lockfileVersion: '\?9\.0'\?" "$given/$lock" || {
        echo "$lock is not of version 9.0, which pnpm $version reads. Write a recipe of your own from this one, with your version of pnpm" >&2
        exit 1
    }
    # A pnpmfile is a program, and --ignore-scripts does not count for it. One can also come from a package that "configDependencies" of
    # pnpm-workspace.yaml names. So none runs, unless the entry names
    # the project's own itself; its folder is not enough.
    options=(--ignore-pnpmfile)
    for hook in "${hooks[@]}"; do [[ $(dirname "$hook") != "$(dirname "$lock")" ]] || options=(); done
    # As an option too: pnpm-workspace.yaml counts more than the variable, and could bring another pnpm.
    (cd "$project/$(dirname "$lock")" && pnpm install --frozen-lockfile --ignore-scripts "${options[@]}" --config.manage-package-manager-versions=false \
        --store-dir /tmp/store --package-import-method copy)
done
take_files_back
rm -rf "$HOME/.cache/pnpm" "$HOME/.local"
hand_over "$tools"
