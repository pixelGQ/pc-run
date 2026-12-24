#!/bin/bash
# Comes with pc-run, by "recipe": "npm" in the layer of an environment: a project with a package-lock.json. "inputs" names that
# file, "reads" its package.json and those of its workspaces. Several lock files give one node_modules beside each.
. "$(dirname "$0")/common.sh"

[[ -n $(find "$given" -name package-lock.json -print -quit) ]] || { echo 'no package-lock.json is among the "inputs"' >&2; exit 1; }
guest_node /tmp/node
export PATH=/tmp/node/bin:$PATH
bring_files
while IFS= read -r -d '' lock; do
    (cd "$project/$(dirname "$lock")" && npm ci --loglevel=error)
done < <(cd "$given" && find . -name package-lock.json -print0)
take_files_back
hand_over
