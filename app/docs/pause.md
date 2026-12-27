# The pause: make your scripts wait while the PC is yours

[Русский](ru/pause.md)

When you press Pause, the program writes a small file. Scripts that look at it before they start a test wait until the pause is over. Three steps:

1. Choose a place for the file, for example `C:\Tests\pause.json`. The folder must be there, and you must be allowed to write into it.
2. Put one of the two scripts below in front of your tests.
3. Open the settings file (the settings page of the program shows where it is), add these two lines after its first `{`, and the button appears:

   ```json
   "pause_file": "C:\\Tests\\pause.json",
   "pause_readers_installed": true,
   ```

## Shell (Git Bash, WSL, Linux)

`PAUSE_FILE=/c/Tests/pause.json sh wait-for-pc.sh && npm test`:

```sh
#!/bin/sh
# wait-for-pc.sh: waits while the PC is paused in Test Queue, then ends
file=${PAUSE_FILE:?the pause_file from the settings}

text() { sed -n "s/.*\"$1\" *: *\"\([^\"]*\)\".*/\1/p" "$file" 2>/dev/null | head -n 1; }
seconds() { [ -n "$1" ] && date -u -d "$1" +%s 2>/dev/null || echo 0; }
paused() {
  grep -qs '"protocol" *: *1 *[,}]' "$file" || return 1
  since=$(seconds "$(text since)")
  [ "$since" -gt 0 ] || return 1
  end=$(seconds "$(text until)"); longest=$((since + 12 * 3600))
  [ "$end" -gt 0 ] && [ "$end" -lt "$longest" ] || end=$longest
  [ "$(date +%s)" -lt "$end" ]
}

if paused; then
  echo "The PC is paused, this waits."
  while paused; do sleep "${EVERY:-15}"; done
fi
```

## PowerShell (5.1 and 7)

`.\wait-for-pc.ps1 -File C:\Tests\pause.json; npm test`

Windows runs no script files unless you allow it. Once, in PowerShell: `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`. This lets scripts run that were written on this PC.

```powershell
# wait-for-pc.ps1: waits while the PC is paused in Test Queue, then ends
param([string]$File = $env:PAUSE_FILE, [int]$Every = 15)

function Get-Time($Value) {
    # PowerShell 7 has already made a date of it, 5.1 has not.
    if ($Value -is [DateTime]) { return $Value.ToUniversalTime() }
    [DateTime]::Parse($Value, [Globalization.CultureInfo]::InvariantCulture, 'AssumeUniversal, AdjustToUniversal')
}
function Test-Paused {
    try {
        $note = [IO.File]::ReadAllText($File) | ConvertFrom-Json
        $end = (Get-Time $note.since).AddHours(12)
        if ($note.until -and (Get-Time $note.until) -lt $end) { $end = Get-Time $note.until }
        $note.protocol -eq 1 -and [DateTime]::UtcNow -lt $end
    } catch { $false }
}

if (Test-Paused) {
    'The PC is paused, this waits.'
    while (Test-Paused) { Start-Sleep $Every }
}
```

## GitHub Actions with a runner on this PC

Make it the first step of the job. The time it waits counts for `timeout-minutes` (6 hours unless you set it). The account of the runner needs the `Set-ExecutionPolicy` from above, too.

```yaml
steps:
  - name: Wait while the PC is taken
    shell: powershell
    run: C:\Tests\wait-for-pc.ps1 -File C:\Tests\pause.json
```

## pc-run

[pc-run](https://github.com/pixelGQ/pc-run) reads the file by itself from version 0.3 on: waiting jobs keep their place, and "Stop them now" works too. Its guide has the settings for both sides.

## The file

```json
{"protocol":1,"since":"2026-01-31T10:00:00Z","until":"2026-01-31T11:00:00Z","stop":false}
```

What a reader does:

- **While it is valid, start no test.** It is valid until `until`, but never longer than 12 hours after `since`, also when `until` is later or `null`. No file, a file that cannot be read, another `protocol` or a time that has passed: no pause.
- **`stop` says what happens to running tests.** `false`, or no `stop` at all: they end normally. `true`: stop them now. "Stop them now" in the window writes it later, so look again while tests run. The two scripts above leave it aside: with them running tests always end normally.
- **Do not change the file.** The program writes it whole, moves it into place, and removes it when you resume.

What the program writes:

- "Until I resume" is written as 12 hours.
- **A game** is written as 30 minutes, and anew every five while it runs, with the same `since`. If the program is killed, the tests go on by themselves. A game is what Steam says it runs: the program reads two numbers of Steam in the registry every few seconds and changes nothing there. Tools started from Steam count too. Its pause ends with the game, with this program, or after 12 hours of play.
- A pause that you set yourself stays as you set it. If it runs out during a game, that of the game follows. If you resume the tests during a game, they run until the next one.
- What really ends a pause stands only in the program's own `pause-ends.json` beside the settings.
