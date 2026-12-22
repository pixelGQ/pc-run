#!/bin/bash
# check-examples.sh: runs the two scripts of docs/status-files.md and looks at the files they write.
# Needs jq, and for the second one PowerShell (pwsh, or docker with its image).
set -eu
cd "$(dirname "$(readlink -f "$0")")/.."
work=$(mktemp -d); trap 'rm -rf "$work"' EXIT
code() { awk -v start="\`\`\`$1" '$0 == start { on = 1; next } $0 == "```" { on = 0 } on' docs/status-files.md; }
code sh >"$work/status.sh"; code powershell >"$work/status.ps1"
seen() {  # seen <folder> <filter>
  local file; file=$(ls "$1"/*.json); jq -e "$2" "$file" >/dev/null || { echo "wrong: $2"; cat "$file"; exit 1; }
}
folder() { mkdir -p "$work/$1"; chmod 777 "$work/$1"; echo "$work/$1"; }

export STATUS_FOLDER
STATUS_FOLDER=$(folder passed); sh "$work/status.sh" shop 'He said "a\b"' sh -c "cp $STATUS_FOLDER/*.json $work/while.json"
jq -e '.protocol == 1 and .state == "running" and .ended == null and .title == "He said \"a\\b\""' "$work/while.json" >/dev/null
seen "$STATUS_FOLDER" '.state == "passed" and (.since | fromdate) <= (.ended | fromdate)'
STATUS_FOLDER=$(folder failed); ! sh "$work/status.sh" shop tests false
seen "$STATUS_FOLDER" '.state == "failed"'
STATUS_FOLDER=$(folder stopped); sh "$work/status.sh" shop tests sleep 3 & sleep 1; kill $!; wait $! || true
seen "$STATUS_FOLDER" '.state == "stopped"'
echo "shell: ok"

if command -v pwsh >/dev/null; then shell=(pwsh)
else shell=(docker run --rm --memory 600m --user "$(id -u):$(id -g)" -e HOME=/tmp -v "$work:$work" -e STATUS_FOLDER "${POWERSHELL_IMAGE:-mcr.microsoft.com/powershell:7.4-ubuntu-22.04}" pwsh); fi
run() { "${shell[@]}" -NoProfile -Command "& '$work/status.ps1' -Project shop -Title 'He said \"ы\"' -Command { $1 }"; }
STATUS_FOLDER=$(folder ps-passed); run "Copy-Item $STATUS_FOLDER/*.json $work/while-ps.json"
jq -e '.protocol == 1 and .state == "running" and .ended == null and .title == "He said \"ы\""' "$work/while-ps.json" >/dev/null
seen "$STATUS_FOLDER" '.state == "passed" and (.since | fromdate) <= (.ended | fromdate)'
STATUS_FOLDER=$(folder ps-failed); ! run 'sh -c "exit 3"'
seen "$STATUS_FOLDER" '.state == "failed"'
STATUS_FOLDER=$(folder ps-thrown); ! run 'throw 1' 2>/dev/null
seen "$STATUS_FOLDER" '.state == "failed"'
echo "PowerShell: ok"
