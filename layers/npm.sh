#!/bin/bash
# Comes with pc-run, by "recipe": "npm" in the layer of an environment: a project with a package-lock.json. "inputs" names that
# file, "reads" its package.json and those of its workspaces. Several lock files give one node_modules beside each.
. "$(dirname "$0")/common.sh"

mapfile -d '' -t locks < <(named package-lock.json)
[[ ${#locks[@]} != 0 ]] || { echo 'no package-lock.json is among the "inputs"' >&2; exit 1; }
guest_node /tmp/node
export PATH=/tmp/node/bin:$PATH
bring_files
for lock in "${locks[@]}"; do
    (cd "$project/$(dirname "$lock")" && npm ci --loglevel=error)
done
take_files_back
hand_over
