# Runs build-image.ps1 on Linux against stand-ins for Hyper-V, curl.exe and tar.exe: the order of the steps, the CD,
# the change in Ubuntu's disk, and what is left after a failure. Started by test_image.py.
$ErrorActionPreference = 'Stop'
$root = [IO.Path]::Combine([IO.Path]::GetTempPath(), 'image-test-' + [Guid]::NewGuid().ToString('N'))
$null = New-Item -ItemType Directory -Path $root
$latin = [Text.Encoding]::GetEncoding(28591)
$script:wrong = 0

function Assert([bool]$Good, [string]$What) {
    if ($Good) { Write-Host "ok    $What" } else { Write-Host "WRONG $What"; $script:wrong++ }
}

# A small stand-in for Ubuntu's disk. The setting lies across the border of two 16 MB parts.
$setting = "# to update this file, run dpkg-reconfigure cloud-init`ndatasource_list: [ Azure ]`n"
$at = 16MB - 40
$disk = New-Object byte[] (17MB)
$latin.GetBytes($setting).CopyTo($disk, $at)
$ubuntu = [IO.Path]::Combine($root, 'ubuntu.vhd')
[IO.File]::WriteAllBytes($ubuntu, $disk)
$node = [IO.Path]::Combine($root, 'node')
[IO.File]::WriteAllBytes($node, [byte[]](1..255 * 20 + 13, 10))

$system = [IO.Path]::Combine($root, 'System32')
$null = New-Item -ItemType Directory -Path $system
[IO.File]::WriteAllText("$system/curl.exe", @"
#!/bin/sh
echo curl >> '$root/tools'
for word; do before=`$last; last=`$word; [ "`$before" = --output ] && out=`$word; done
case `$last in *cloud-images*) cp '$ubuntu' "`$out" ;; *) cp '$node' "`$out" ;; esac
"@.Replace("`r", ''))
[IO.File]::WriteAllText("$system/tar.exe", "#!/bin/sh`ncp `"`$2`" `"`$4/ubuntu.vhd`"`n")
chmod +x "$system/curl.exe" "$system/tar.exe"
$env:SystemRoot = $root

$module = [IO.Path]::Combine($root, 'modules', 'Hyper-V')
$null = New-Item -ItemType Directory -Path $module
[IO.File]::WriteAllText("$module/Hyper-V.psm1", @'
$global:machines = New-Object Collections.ArrayList
function Get-VMHost { 'host' }
function Get-VM($Id) { $global:machines.ToArray() | Where-Object { !$Id -or $_.Id -eq $Id } }
function New-VM($Name, $Generation, $MemoryStartupBytes, [switch]$NoVHD, $Path) {
    if ($global:scenario -eq 'no-vm') { throw 'Hyper-V refused' }
    $vm = [pscustomobject]@{ Name = $Name; Id = [Guid]::NewGuid(); State = 'Off'; Cards = 1; Disks = @(); Cd = ''; Firmware = '' }
    $null = $global:machines.Add($vm)
    $vm
}
function Get-VMNetworkAdapter($VM) { if ($VM.Cards) { $VM } }
function Remove-VMNetworkAdapter([Parameter(ValueFromPipeline)]$Card) { process { $Card.Cards = 0 } }
function Set-VM($VM, $ProcessorCount, [switch]$StaticMemory, $AutomaticStartAction, $AutomaticStopAction, $CheckpointType) {}
function Add-VMHardDiskDrive($VM, $ControllerType, $ControllerNumber, $ControllerLocation, $Path) { $VM.Disks += [pscustomobject]@{ Path = $Path } }
function Get-VMHardDiskDrive($VM) { $VM.Disks }
function Add-VMDvdDrive($VM, $ControllerNumber, $ControllerLocation, $Path) { $VM.Cd = $Path }
function Set-VMFirmware($VM, $EnableSecureBoot, $SecureBootTemplate, $FirstBootDevice) { $VM.Firmware = "$EnableSecureBoot $SecureBootTemplate $($FirstBootDevice.Path)" }
function Stop-VM($VM, [switch]$TurnOff, [switch]$Force) { $VM.State = 'Off' }
function Remove-VM($VM, [switch]$Force) { $global:machines.Remove($VM) }
function New-VHD($Path, $SizeBytes, $ParentPath, [switch]$Fixed, [switch]$Differencing) {
    if ($Fixed) { [IO.File]::WriteAllBytes($Path, (New-Object byte[] ($SizeBytes + 512))) }
    else { [IO.File]::WriteAllText($Path, "child of $ParentPath, read-only: $((Get-Item $ParentPath).IsReadOnly)") }
}
function Convert-VHD($Path, $DestinationPath, $VHDType, $BlockSizeBytes) { Copy-Item $Path $DestinationPath }
function Start-VM($VM) {
    $first = [IO.Path]::GetFileName($VM.Cd) -eq 'setup.iso'
    $global:boots += [pscustomobject]@{ Cd = [IO.File]::ReadAllBytes($VM.Cd); Cards = $VM.Cards; Firmware = $VM.Firmware
        Disk = $VM.Disks[0].Path; Child = $(if (!$first) { [IO.File]::ReadAllText($VM.Disks[0].Path) }) }
    $VM.State = 'Running'
    if ($global:scenario -eq 'hangs') { return }
    $text = if ($first) { 'built' } else { 'proven' }
    if ($global:scenario -eq "not-$text") { $text = 'failed' }
    $stream = [IO.File]::OpenWrite($VM.Disks[1].Path)
    $bytes = [Text.Encoding]::ASCII.GetBytes("PC-RUN-IMAGE $text`nmore")
    $stream.Write($bytes, 0, $bytes.Length)
    $stream.Dispose()
    $VM.State = 'Off'
}
Export-ModuleMember -Function *
'@)
$env:PSModulePath = [IO.Path]::Combine($root, 'modules') + [IO.Path]::PathSeparator + $env:PSModulePath
Import-Module Hyper-V

# The script with the sums of the stand-ins, less free space, and Windows' line ends in the files for the guest.
$copy = [IO.Path]::Combine($root, 'image')
$null = New-Item -ItemType Directory -Path $copy
foreach ($file in Get-ChildItem -LiteralPath $PSScriptRoot -File) {
    [IO.File]::WriteAllText("$copy/$($file.Name)", [IO.File]::ReadAllText($file.FullName).Replace("`n", "`r`n"))
}
$text = [IO.File]::ReadAllText("$copy/build-image.ps1")
$sums = @([regex]::Matches($text, "[0-9a-f]{64}") | ForEach-Object Value)
$text = $text.Replace($sums[0], (Get-FileHash $ubuntu).Hash.ToLower()).Replace($sums[1], (Get-FileHash $node).Hash.ToLower())
$text = $text.Replace('$freeNeeded = 45GB', '$freeNeeded = 1MB').Replace('$disk $seed 20', '$disk $seed 0.02')
$text = $text.Replace('[int]$Minutes', '[double]$Minutes')
# Linux has no access lists: they are a table here, path -> owner, then who:rights. What judges them is the script's own.
foreach ($part in @{
        'Get-Rights' = @'
function Get-Rights([string]$Path) {
    $item = @($global:rights[$Path])
    if (!$item[0]) { $item = @('S-1-5-18') }
    return @{ owner = $item[0]; rules = @($item | Select-Object -Skip 1 | ForEach-Object { $part = $_ -split ':'; @{ who = $part[0]; rights = [int]$part[1] } }) }
}
'@
        'Test-Trusted' = "function Test-Trusted([string]`$Who) { return `$Who -eq 'S-1-5-18' }"
        'New-ClosedFolder' = 'function New-ClosedFolder([string]$Path) { $global:closed += $Path; $null = [IO.Directory]::CreateDirectory($Path) }'
    }.GetEnumerator()) {
    $function = [regex]::Match($text, "(?ms)^function $($part.Key)\(.*?^\}\r?$")
    if (!$function.Success) { throw "$($part.Key) is not in the script" }
    $text = $text.Remove($function.Index, $function.Length).Insert($function.Index, $part.Value)
}
$global:rights = @{}
[IO.File]::WriteAllText("$copy/build-image.ps1", $text)

function Invoke-Build([string]$Scenario, [string]$Folder) {
    $global:scenario = $Scenario
    $global:boots = @()
    $global:closed = @()
    $global:machines.Clear()
    $null = $global:machines.Add([pscustomobject]@{ Name = 'somebody-else'; Id = [Guid]::NewGuid(); State = 'Running' })
    try { & "$copy/build-image.ps1" -Folder $Folder 6>$null; return '' } catch { return [string]$_ }
    finally {
        Assert ($global:machines.Count -eq 1 -and $global:machines[0].State -eq 'Running') "$Scenario`: no guest is left, the other one runs on"
    }
}

# Reads a CD the way a file system does: the label, then the files of the root folder.
function Read-Cd([byte[]]$Cd) {
    $files = @{ label = $latin.GetString($Cd, 16 * 2048 + 40, 32).TrimEnd() }
    $next = [BitConverter]::ToInt32($Cd, 16 * 2048 + 156 + 2) * 2048
    while ($Cd[$next] -ne 0) {
        $name = $latin.GetString($Cd, $next + 33, $Cd[$next + 32])
        $files[$name] = $latin.GetString($Cd, [BitConverter]::ToInt32($Cd, $next + 2) * 2048, [BitConverter]::ToInt32($Cd, $next + 10))
        $next += $Cd[$next]
    }
    return $files
}

try {
    $folder = "$root/new"
    $message = Invoke-Build 'good' $folder
    Assert ($message -eq '') "a build ends well $message"
    Assert ((@(Get-ChildItem -Force $folder).Name -join ' ') -ceq 'base.vhdx') 'only base.vhdx is left'
    Assert ($global:closed.Count -eq 3 -and $global:closed[0] -ceq $folder -and $global:closed[1] -ceq "$folder/download" -and
        $global:closed[2] -like "$folder/build-*") 'the folder, the downloads and the build folder are made closed'
    $base = [IO.File]::ReadAllBytes("$folder/base.vhdx")
    $patched = $latin.GetString($base, $at, $setting.Length)
    Assert ($patched.TrimStart("`n") -ceq "datasource_list: [ NoCloud ]`n" -and $base.Length -eq $disk.Length) 'cloud-init is told to read the CD'
    $latin.GetBytes($setting).CopyTo($base, $at)
    Assert ([Linq.Enumerable]::SequenceEqual($base, $disk)) 'nothing else in the disk changed'
    Assert ((Get-Item "$folder/base.vhdx").IsReadOnly) 'base.vhdx is read-only'
    Assert ($global:boots.Count -eq 2 -and !($global:boots.Cards | Where-Object { $_ })) 'two boots, both without a network card'
    Assert (!($global:boots | Where-Object { $_.Firmware -cne "On MicrosoftUEFICertificateAuthority $($_.Disk)" })) 'Secure Boot is on'
    Assert ($global:boots[1].Child -like 'child of */base.vhdx, read-only: True') 'the proof runs on a child of the finished image'
    $cd = Read-Cd $global:boots[0].Cd
    Assert ($cd.label -ceq 'cidata' -and $cd.Count -eq 9) 'the setup CD has its label, two folder entries and six files'
    foreach ($name in 'meta-data', 'user-data', 'provision.sh', 'pc-run.service', 'pc-run.target') {
        Assert ($cd[$name] -ceq [IO.File]::ReadAllText("$PSScriptRoot/$name")) "$name arrives whole, with Unix line ends"
    }
    Assert ($cd['node.tar.xz'] -ceq $latin.GetString([IO.File]::ReadAllBytes($node))) 'the archive arrives unchanged'
    $cd = Read-Cd $global:boots[1].Cd
    Assert ($cd.label -ceq 'cidata' -and $cd['launch.sh'] -ceq [IO.File]::ReadAllText("$PSScriptRoot/check.sh")) 'the proof CD brings check.sh as launch.sh'

    $global:scenario = 'good'
    $global:boots = @()
    try { & "$copy/build-image.ps1" -Folder "$root/name" -VMName 'somebody-else' 6>$null; $message = '' } catch { $message = [string]$_ }
    Assert ($message -like '*exists already*' -and $global:boots.Count -eq 0 -and $global:machines.Count -eq 1 -and $global:machines[0].State -eq 'Running') 'the name of another guest is refused, and that guest runs on'

    $message = Invoke-Build 'again' $folder
    Assert ($message -like '*exists already*' -and $global:boots.Count -eq 0) 'an existing base.vhdx stops the build before it starts'

    foreach ($case in @('no-vm', '*refused*'), @('hangs', '*did not turn itself off*'), @('not-built', "*did not report 'built'*"), @('not-proven', "*did not report 'proven'*")) {
        $folder = "$root/$($case[0])"
        $null = New-Item -ItemType Directory -Path $folder
        [IO.File]::WriteAllText("$folder/other.txt", 'not ours')
        $message = Invoke-Build $case[0] $folder
        Assert ($message -like $case[1]) "$($case[0]): says why"
        Assert ((@(Get-ChildItem -Force $folder).Name -join ' ') -ceq 'download other.txt') "$($case[0]): only the checked downloads stay"
    }
    [IO.File]::Delete("$root/tools")
    $message = Invoke-Build 'good' $folder
    Assert ($message -eq '' -and !(Test-Path "$root/tools")) 'the next build uses the checked downloads'
    Assert ((@(Get-ChildItem -Force $folder).Name -join ' ') -ceq 'base.vhdx other.txt') 'and cleans them up'

    $everybody = 'S-1-5-11:{0}' -f 0x301BF
    $taken = "$root/taken"
    $null = New-Item -ItemType Directory -Path "$taken/download"
    $archive = "$taken/download/" + [regex]::Match($text, "ubuntu-24[^'/]*\.tar\.gz").Value
    [IO.File]::WriteAllText($archive, 'x')
    foreach ($case in @('others may change the folder', $taken, @('S-1-5-18', $everybody)), @('another account made the folder first', $taken, @('S-1-5-21-1')),
        @('others may change the downloads', "$taken/download", @('S-1-5-18', $everybody)), @('others may change a download', $archive, @('S-1-5-18', $everybody)),
        @('others may swap a folder on the way', $root, @('S-1-5-18', 'S-1-5-11:64'))) {
        $global:rights = @{ $case[1] = $case[2] }
        [IO.File]::Delete("$root/tools")
        $message = Invoke-Build 'open' $taken
        Assert ($message -like "Other accounts of the PC own $($case[1]) or*" -and !(Test-Path "$root/tools") -and
            $global:closed.Count -eq 0) "$($case[0]): refused before anything is made or downloaded"
    }
    $global:rights = @{}

    [IO.File]::WriteAllText($node, 'changed on the way')
    $message = Invoke-Build 'good' "$root/sum"
    Assert ($message -like '*another SHA-256*' -and $global:boots.Count -eq 0) 'a changed download stops the build'
} finally { Remove-Item -Recurse -Force -LiteralPath $root }
if ($script:wrong) { Write-Host "$($script:wrong) wrong"; exit 1 }
Write-Host 'all good'
