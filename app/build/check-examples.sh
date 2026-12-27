#!/bin/bash
# check-examples.sh: runs the scripts of docs/status-files.md and docs/pause.md and looks at what they do.
# Linux, or Git Bash on Windows. Needs jq, and for the second half PowerShell (pwsh, or docker with its image).
set -eu
cd "$(dirname "$(readlink -f "$0")")/.."
work=$(mktemp -d); trap 'rm -rf "$work"' EXIT
code() { tr -d '\r' <"docs/$2.md" | awk -v start="\`\`\`$1" '$0 == start { on = 1; next } $0 == "```" { on = 0 } on'; }
code sh status-files >"$work/status.sh"; code powershell status-files >"$work/status.ps1"
code sh pause >"$work/wait.sh"; code powershell pause >"$work/wait.ps1"
wrong() { echo "wrong: $*"; exit 1; }
seen() {  # seen <folder> <filter>
  local file; file=$(ls "$1"/*.json); jq -e "$2" "$file" >/dev/null || { cat "$file"; wrong "$2"; }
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
echo "shell, status: ok"

export PAUSE_FILE="$(folder pause)/pause.json"
utc() { date -u -d "$1" +%Y-%m-%dT%H:%M:%SZ; }
note() { printf '{"protocol":%s,"since":"%s","until":%s,"stop":false}\n' "$1" "$(utc "$2")" "$([ -n "$3" ] && echo "\"$(utc "$3")\"" || echo null)" >"$PAUSE_FILE"; }
# waits <seconds to watch it> <yes or no> <what>: whether the script in `waiting` still waits after that time
waits() {
  local code=0; timeout "$1" "${waiting[@]}" >"$work/said" 2>&1 || code=$?
  case $code in 124) code=yes ;; 0) code=no ;; *) cat "$work/said"; wrong "$3: it ended with $code" ;; esac
  [ $code = "$2" ] || { cat "$PAUSE_FILE" "$work/said"; wrong "$3: does it wait? $code"; }
}
pauses() {  # pauses <seconds to watch it>
  rm -f "$PAUSE_FILE"; waits "$1" no "no file"
  echo '{"proto' >"$PAUSE_FILE"; waits "$1" no "a broken file"
  note 1 "-1 hour" "-1 minute"; waits "$1" no "a pause that is over"
  note 1 "-13 hours" "+1 hour"; waits "$1" no "longer than 12 hours"
  note 1 "-13 hours" ""; waits "$1" no "no end, for longer than 12 hours"
  note 2 "-1 minute" "+1 hour"; waits "$1" no "another protocol"
  note 1 "-1 minute" "+1 hour"; waits "$1" yes "a pause"
  grep -q "The PC is paused" "$work/said" || wrong "it does not say why it waits"
  note 1 "-1 minute" ""; waits "$1" yes "a pause without an end"
  local start=$SECONDS; note 1 "-1 minute" "+$(($1 + 3)) seconds"; waits $(($1 * 3 + 6)) no "a pause that ends"
  [ $((SECONDS - start)) -ge $(($1 + 2)) ] || wrong "it did not wait for the end"
}
export EVERY=1; waiting=(sh "$work/wait.sh"); pauses 2
echo "shell, pause: ok"

here() { if command -v cygpath >/dev/null; then cygpath -m "$1"; else echo "$1"; fi; }
work=$(here "$work")
if [ $# -gt 0 ]; then shell=("$@")
elif command -v pwsh >/dev/null; then shell=(pwsh)
else shell=(docker run --rm --memory 600m --user "$(id -u):$(id -g)" -e HOME=/tmp -v "$work:$work" -e STATUS_FOLDER -e PAUSE_FILE "${POWERSHELL_IMAGE:-mcr.microsoft.com/powershell:7.4-ubuntu-22.04}" pwsh); fi
run() { "${shell[@]}" -NoProfile -ExecutionPolicy Bypass -Command "& '$work/status.ps1' -Project shop -Title 'He said \"a\"' -Command { $1 }"; }
STATUS_FOLDER=$(folder ps-passed); run "Copy-Item $STATUS_FOLDER/*.json $work/while-ps.json"
jq -e '.protocol == 1 and .state == "running" and .ended == null and (.title | startswith("He said"))' "$work/while-ps.json" >/dev/null
seen "$STATUS_FOLDER" '.state == "passed" and (.since | fromdate) <= (.ended | fromdate)'
STATUS_FOLDER=$(folder ps-failed); ! run 'sh -c "exit 3"'
seen "$STATUS_FOLDER" '.state == "failed"'
STATUS_FOLDER=$(folder ps-thrown); ! run 'throw 1' 2>/dev/null
seen "$STATUS_FOLDER" '.state == "failed"'
echo "${shell[0]}, status: ok"
PAUSE_FILE=$(here "$PAUSE_FILE"); waiting=("${shell[@]}" -NoProfile -ExecutionPolicy Bypass -File "$work/wait.ps1" -Every 1); pauses 8
echo "${shell[0]}, pause: ok"
