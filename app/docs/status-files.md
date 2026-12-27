# Status files: show the jobs of any script

[Русский](ru/status-files.md)

Name a folder in the settings file, and every job that has a file in it shows up in the tray program:

```text
"sources": [{ "kind": "status", "name": "My scripts", "folder": "C:\\Tests\\status" }]
```

On the first start the program makes such a folder and the settings file for you. There can be several folders.

## One file per job

`<id>.json`, UTF-8, at most 16 KB. The id is yours: up to 100 letters, digits, `.`, `_` and `-`, not starting with a dot.
Use a new id for each run.

```json
{
  "protocol": 1,
  "project": "shop",
  "title": "All tests",
  "detail": "checkout, PR 204",
  "state": "running",
  "since": "2026-01-31T10:00:00Z",
  "ended": null,
  "memory_mb": 2048,
  "expected_s": 300
}
```

| Key | | Meaning |
| --- | --- | --- |
| `protocol` | needed | always `1` |
| `project` | needed | whose job it is; name, colour and mark of a project come from the settings, `projects` |
| `title` | needed | what runs; the first 80 characters are shown |
| `detail` | | a second line, such as a branch |
| `state` | needed | `waiting`, `running`, `passed`, `failed` or `stopped` |
| `since` | needed | start of a running job, arrival of a waiting one; UTC with `Z` |
| `ended` | | the end; without it the last change of the file counts |
| `memory_mb` | | the job's share in the memory bar while it runs |
| `expected_s` | | how long it usually takes, in seconds |

Other keys are ignored. The program only reads: it never changes, deletes or runs anything it finds here.

## Rules for the writer

1. Write the whole file under another ending, such as `<id>.new`, and move it into place. A file that cannot be read
   keeps the job as it was before.
2. Touch the file of a waiting or running job at least every 30 seconds. After 90 seconds without a change the job is shown as lost.
3. Write the last state when the job ends. After a day an ended job is no longer shown; delete its file whenever you like.

## Shell (Git Bash, WSL, Linux)

`status.sh <project> <title> <command...>` runs the command and keeps its file up to date:

```sh
#!/bin/sh
folder=${STATUS_FOLDER:?the folder from the settings file}
project=$1 title=$2; shift 2
file=$folder/$(date +%s)-$$.json
since=$(date -u +%Y-%m-%dT%H:%M:%SZ)

quoted() { printf '"%s"' "$(printf %s "$1" | tr -d '\000-\037' | sed 's/[\\"]/\\&/g')"; }
report() {  # report <state> <end or null>
  printf '{"protocol":1,"project":%s,"title":%s,"state":"%s","since":"%s","ended":%s}\n' \
    "$(quoted "$project")" "$(quoted "$title")" "$1" "$since" "$2" >"$file.new" && mv -f "$file.new" "$file"
}

report running null
while sleep 20; do touch -c "$file"; done >/dev/null 2>&1 &
beat=$!
state=stopped
trap 'kill $beat; report $state "\"$(date -u +%Y-%m-%dT%H:%M:%SZ)\""' EXIT
trap 'exit 130' INT TERM
"$@"
code=$?
[ $code = 0 ] && state=passed || state=failed
exit $code
```

## PowerShell (5.1 and 7)

`.\status.ps1 -Project shop -Title 'All tests' -Command { npm test }`

Windows runs no script files unless you allow it. Once, in PowerShell: `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`. This lets scripts run that were written on this PC.

```powershell
param([string]$Project, [string]$Title, [scriptblock]$Command, [string]$Folder = $env:STATUS_FOLDER)
$file = [IO.Path]::Combine($Folder, "$([DateTimeOffset]::UtcNow.ToUnixTimeSeconds())-$PID.json")
$job = [ordered]@{ protocol = 1; project = $Project; title = $Title; state = 'running'; since = ''; ended = $null }

function Get-Utc { [DateTime]::UtcNow.ToString('yyyy-MM-ddTHH:mm:ssZ', [Globalization.CultureInfo]::InvariantCulture) }
function Write-Report {
    [IO.File]::WriteAllText("$file.new", ($job | ConvertTo-Json -Compress))
    if ([IO.File]::Exists($file)) { [IO.File]::Replace("$file.new", $file, [NullString]::Value) }
    else { [IO.File]::Move("$file.new", $file) }
}

$job.since = Get-Utc
Write-Report
$beat = [PowerShell]::Create().AddScript({
    param($file)
    while ($true) { Start-Sleep 20; [IO.File]::SetLastWriteTimeUtc($file, [DateTime]::UtcNow) }
}).AddArgument($file)
$null = $beat.BeginInvoke()
$job.state = 'stopped'
try {
    $global:LASTEXITCODE = 0
    & $Command
    $job.state = if ($? -and $LASTEXITCODE -eq 0) { 'passed' } else { 'failed' }
} catch {
    $job.state = 'failed'
    throw
} finally {
    $beat.Stop()
    $job.ended = Get-Utc
    Write-Report
}
exit $LASTEXITCODE
```
