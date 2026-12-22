# Installs the program silently for the current user, starts it, removes it and looks for anything left behind.
# For a throwaway Windows, such as GitHub's runner: it needs a user that has no Test Queue yet.
param([Parameter(Mandatory)][string]$Installer)
$ErrorActionPreference = 'Stop'
$program = "$env:LOCALAPPDATA\Test Queue\test-queue.exe"
$run = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run'
$uninstall = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\Test Queue'
$settings = "$env:APPDATA\local.test-queue.tray"

function Assert($What, $Condition) { if (!$Condition) { throw "not so: $What" }; Write-Output "ok: $What" }
function Get-Entry { (Get-ItemProperty $run -ErrorAction SilentlyContinue).'Test Queue' }

Assert 'nothing is installed yet' (!(Test-Path $program) -and !(Test-Path $settings))
Start-Process $Installer '/S' -Wait
Assert 'the program is there' (Test-Path $program)
Assert 'it starts with Windows' ((Get-Entry) -eq "`"$program`" --quiet")
Assert 'no icon on the desktop' (!(Test-Path "$([Environment]::GetFolderPath('Desktop'))\Test Queue.lnk"))

Start-Process $program '--quiet'
Start-Sleep 8
Start-Process $program '--quiet'
Start-Sleep 5
Assert 'it runs, once' (@(Get-Process test-queue).Count -eq 1)

$pause = "$env:TEMP\test-queue-pause.json"
New-Item -ItemType Directory -Force $settings | Out-Null
@{ pause_file = $pause; pause_readers_installed = $true } | ConvertTo-Json | Set-Content "$settings\settings.json"
Set-Content $pause '{}'
Start-Process "$env:LOCALAPPDATA\Test Queue\uninstall.exe" '/S /DELETEAPPDATA' -Wait
# The uninstaller goes on from a copy of itself.
foreach ($second in 1..60) { if ((Test-Path $program) -or (Test-Path $uninstall)) { Start-Sleep 1 } }
Start-Sleep 2
Assert 'it does not run any more' (@(Get-Process test-queue -ErrorAction SilentlyContinue).Count -eq 0)
Assert 'the pause is over' (!(Test-Path $pause))
Assert 'the autostart entry is gone' ($null -eq (Get-Entry))
Assert 'the entry in the list of programs is gone' (!(Test-Path $uninstall))
Assert 'its own registry key is gone' (!(Test-Path 'HKCU:\Software\Test Queue'))
foreach ($place in "$env:LOCALAPPDATA\Test Queue", $settings, "$env:LOCALAPPDATA\local.test-queue.tray",
    "$env:APPDATA\Microsoft\Windows\Start Menu\Programs\Test Queue.lnk") {
    Assert "gone: $place" (!(Test-Path $place))
}
