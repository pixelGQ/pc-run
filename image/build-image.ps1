<#
.SYNOPSIS
Builds base.vhdx, the disk image of the offline guest, from Ubuntu's own cloud image.
.EXAMPLE
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\build-image.ps1 -Folder D:\pc-run-image
#>
#Requires -Version 5.1
#Requires -Modules Hyper-V
#Requires -RunAsAdministrator
[CmdletBinding()]
param(
    # Where base.vhdx goes; made when it is missing, closed to the other accounts of the PC. One that they may change is refused.
    [Parameter(Mandatory = $true)][ValidateNotNullOrEmpty()][string]$Folder,
    # The temporary guest: its name, which must be free, and its memory. Without a name it gets one of its own.
    [ValidatePattern('\A[A-Za-z0-9-]{1,60}\z')][string]$VMName,
    [ValidateRange(2, 16)][int]$MemoryGB = 2,
    # After a failure the temporary folder stays, to look into. The temporary guest is removed in any case.
    [switch]$KeepFailed
)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

# The pinned versions. To renew, change a name together with its sum, from the SHA256SUMS or SHASUMS256.txt beside the file.
$ubuntu = @{
    Uri    = 'https://cloud-images.ubuntu.com/releases/noble/release-20261213/ubuntu-24.04-server-cloudimg-amd64-azure.vhd.tar.gz'
    Sha256 = '0fcfab05f9dcd42156621e91e81866fc0d03a0120adce0a58345fbd45e8c785a'
}
$node = @{
    Uri    = 'https://nodejs.org/dist/v24.24.0/node-v24.24.0-linux-x64.tar.xz'
    Sha256 = 'e18f625c59096773a08eabc889e41a9b44a265478ca3ad36441b66f8216dde17'
}
$freeNeeded = 45GB

$id = [Guid]::NewGuid().ToString('N').Substring(0, 8)
if (!$VMName) { $VMName = "pc-run-image-$id" }
# The guest that runs now; only this one is ever stopped or removed.
$script:guest = $null

function Write-Step([string]$Text) { Write-Host ('{0:HH:mm:ss}  {1}' -f (Get-Date), $Text) }

# Windows' own programs, whatever else is in PATH.
function Invoke-Tool([string]$Tool, [string[]]$Arguments) {
    & ([IO.Path]::Combine($env:SystemRoot, 'System32', $Tool)) @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$Tool ended with exit code $LASTEXITCODE" }
}

# Hyper-V can hold a file for some seconds after its guest is gone.
function Remove-Own([string]$Path) {
    for ($try = 1; Test-Path -LiteralPath $Path; $try++) {
        try { Remove-Item -Recurse -Force -LiteralPath $Path } catch {
            if ($try -ge 10) { throw }
            Start-Sleep -Seconds 2
        }
    }
}

# --- Who else may write. This script runs as administrator, and on most disks every account of the PC may change what lies in
# a new folder: it could swap a file between its check and its use. The same functions as in host.ps1.
$writing = 0x500D0156       # any way to change a file or folder, its rights or its owner
$replacing = 0x100D0040     # of a folder on the way: to delete or rename it or what lies in it; new neighbours do no harm

function Test-Link([string]$Path) {
    return [bool]((Get-Item -Force -LiteralPath $Path).Attributes -band [IO.FileAttributes]::ReparsePoint)
}

function Test-LinkedWay([string]$Path) {
    for (; $Path; $Path = [IO.Path]::GetDirectoryName($Path)) { if ((Test-Path -LiteralPath $Path) -and (Test-Link $Path)) { return $true } }
    return $false
}

function Get-Rights([string]$Path, [bool]$Later) {
    $sid = [Security.Principal.SecurityIdentifier]
    $acl = (Get-Item -Force -LiteralPath $Path).GetAccessControl([Security.AccessControl.AccessControlSections]'Owner, Access')
    return @{ owner = $acl.GetOwner($sid).Value; rules = @($acl.GetAccessRules($true, $true, $sid) | Where-Object {
        $_.AccessControlType -eq 'Allow' -and ($Later -or !($_.PropagationFlags -band [Security.AccessControl.PropagationFlags]::InheritOnly))
    } | ForEach-Object { @{ who = $_.IdentityReference.Value; rights = [int]$_.FileSystemRights } }) }
}

function Test-Trusted([string]$Who) {
    return $Who -in @([Security.Principal.WindowsIdentity]::GetCurrent().User.Value, 'S-1-5-18', 'S-1-5-32-544',
        'S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464',
        'S-1-15-3-1024-2268835264-3721307629-241982045-173645152-1490879176-104643441-2915960892-1612460704') -or $Who.StartsWith('S-1-5-83-')
}

function Test-Open([string]$Path, [int]$Rights = $writing) {
    $found = Get-Rights $Path ($Rights -eq $writing)  # of what is ours also the entries that only later files in it will get
    if (!(Test-Trusted $found.owner)) { return $true }  # an owner can give himself every right
    # S-1-3-0 and S-1-3-4 stand for the owner.
    return @($found.rules | Where-Object { ($_.rights -band $Rights) -and $_.who -notin @('S-1-3-0', 'S-1-3-4') -and !(Test-Trusted $_.who) }).Count -ne 0
}

function Find-Open([string[]]$Paths) {
    foreach ($path in $Paths) {
        if ((Test-Path -LiteralPath $path) -and (Test-Open $path)) { return $path }
        for ($way = [IO.Path]::GetDirectoryName($path); $way; $way = [IO.Path]::GetDirectoryName($way)) {
            $rights = $replacing
            if (![IO.Path]::GetDirectoryName($way)) { $rights = $rights -band -bnot 0x10000 }  # nobody deletes a whole drive
            if ((Test-Path -LiteralPath $way) -and (Test-Open $way $rights)) { return $way }
        }
    }
    return ''
}

function New-ClosedFolder([string]$Path) {
    $parent = [IO.Path]::GetDirectoryName($Path)
    if ($parent -and !(Test-Path -LiteralPath $parent)) { New-ClosedFolder $parent }
    $acl = New-Object Security.AccessControl.DirectorySecurity
    $acl.SetAccessRuleProtection($true, $false)
    $me = [Security.Principal.WindowsIdentity]::GetCurrent().User
    $acl.SetOwner($me)
    foreach ($who in @($me.Value, 'S-1-5-18', 'S-1-5-32-544') | Select-Object -Unique) {
        $sid = New-Object Security.Principal.SecurityIdentifier $who
        $acl.AddAccessRule((New-Object Security.AccessControl.FileSystemAccessRule $sid, 'FullControl', 'ContainerInherit, ObjectInherit', 'None', 'Allow'))
    }
    $null = [IO.Directory]::CreateDirectory($Path, $acl)
}

# A file of the internet, kept in the download folder only with the right sum.
function Get-Download([hashtable]$Source, [string]$Downloads, [string]$Work) {
    $leaf = $Source.Uri.Substring($Source.Uri.LastIndexOf('/') + 1)
    $kept = [IO.Path]::Combine($Downloads, $leaf)
    if ((Test-Path -LiteralPath $kept) -and (Get-FileHash -Algorithm SHA256 -LiteralPath $kept).Hash -eq $Source.Sha256) {
        return $kept
    }
    $new = [IO.Path]::Combine($Work, $leaf)
    Invoke-Tool 'curl.exe' @('--fail', '--location', '--proto', '=https', '--retry', '3', '--connect-timeout', '30', '--max-time', '1800', '--silent', '--show-error', '--output', $new, $Source.Uri)
    $sum = (Get-FileHash -Algorithm SHA256 -LiteralPath $new).Hash
    if ($sum -ne $Source.Sha256) { throw "$leaf has another SHA-256 than the pinned one: $sum" }
    Move-Item -Force -LiteralPath $new -Destination $kept
    return $kept
}

# tar.exe leaves out the empty parts of a disk image (a sparse file), and Hyper-V takes no such file. So it is written once more, whole.
function Remove-Holes([string]$Path) {
    if (!((Get-Item -LiteralPath $Path).Attributes -band [IO.FileAttributes]::SparseFile)) { return }
    $whole = "$Path.whole"
    $source = [IO.File]::Open($Path, 'Open', 'Read', 'None')
    try {
        $target = [IO.File]::Open($whole, 'CreateNew', 'Write', 'None')
        try { $source.CopyTo($target, 4MB) } finally { $target.Dispose() }
    } finally { $source.Dispose() }
    Remove-Item -LiteralPath $Path
    [IO.File]::Move($whole, $Path)
}

# Ubuntu's image for Azure asks only Azure for its first settings and would ignore a CD. One small file in it says so.
# It is replaced in place by one of the same length: ext4 keeps no checksum of a file's contents.
function Set-Datasource([string]$Disk) {
    $latin = [Text.Encoding]::GetEncoding(28591)
    $old = "# to update this file, run dpkg-reconfigure cloud-init`ndatasource_list: [ Azure ]`n"
    $new = "datasource_list: [ NoCloud ]`n".PadLeft($old.Length, "`n")
    $found = @()
    $buffer = New-Object byte[] (16MB)
    $stream = [IO.File]::Open($Disk, 'Open', 'ReadWrite', 'None')
    try {
        $start = [long]0
        while ($start -lt $stream.Length) {
            $stream.Position = $start
            $count = $stream.Read($buffer, 0, $buffer.Length)
            if ($count -le 0) { throw 'The disk could not be read to its end.' }
            $text = $latin.GetString($buffer, 0, $count)
            $at = $text.IndexOf($old, [StringComparison]::Ordinal)
            while ($at -ge 0) {
                $found += $start + $at
                $at = $text.IndexOf($old, $at + 1, [StringComparison]::Ordinal)
            }
            if ($start + $count -ge $stream.Length) { break }
            # The next part overlaps by one byte less than the text, so that a hit is seen exactly once.
            $start += $count - $old.Length + 1
        }
        if ($found.Count -ne 1) { throw "The setting of cloud-init's datasource is $($found.Count) times in Ubuntu's image, expected once." }
        $stream.Position = $found[0]
        $stream.Write($latin.GetBytes($new), 0, $new.Length)
    } finally { $stream.Dispose() }
}

# A number as ISO 9660 wants it: little-endian, then big-endian.
function Get-Both([uint32]$Value, [int]$Bytes) {
    $little = [byte[]]@(for ($i = 0; $i -lt $Bytes; $i++) { ($Value -shr (8 * $i)) -band 255 })
    $big = [byte[]]$little.Clone()
    [Array]::Reverse($big)
    # The comma keeps PowerShell from taking the array apart.
    return , [byte[]]($little + $big)
}

function Get-DirectoryRecord([byte[]]$Name, [uint32]$Sector, [uint32]$Size, [byte]$Flags) {
    $length = 33 + $Name.Length + (1 - $Name.Length % 2)
    $record = New-Object byte[] $length
    $record[0] = $length
    (Get-Both $Sector 4).CopyTo($record, 2)
    (Get-Both $Size 4).CopyTo($record, 10)
    ([byte[]]@(126, 1, 1, 0, 0, 0, 0)).CopyTo($record, 18)
    $record[25] = $Flags
    (Get-Both 1 2).CopyTo($record, 28)
    $record[32] = $Name.Length
    $Name.CopyTo($record, 33)
    return , $record
}

# Windows has no command that writes a CD image. This is the smallest ISO 9660 one: a label and one folder of files.
# $Files: name on the CD = path here. A text file gets Unix line ends, whatever git made of it on Windows.
function New-SeedCd([string]$Path, [hashtable]$Files) {
    $ascii = [Text.Encoding]::ASCII
    $latin = [Text.Encoding]::GetEncoding(28591)
    $names = [string[]]@($Files.Keys)
    [Array]::Sort($names, [StringComparer]::Ordinal)
    $rootSector = 20
    $sector = 21
    $contents = @{}
    $records = New-Object Collections.Generic.List[byte]
    $records.AddRange((Get-DirectoryRecord ([byte[]]@(0)) $rootSector 2048 2))
    $records.AddRange((Get-DirectoryRecord ([byte[]]@(1)) $rootSector 2048 2))
    foreach ($file in $names) {
        $bytes = [IO.File]::ReadAllBytes($Files[$file])
        if (!$file.EndsWith('.xz')) { $bytes = $latin.GetBytes($latin.GetString($bytes).Replace("`r`n", "`n")) }
        $contents[$file] = $bytes
        $records.AddRange((Get-DirectoryRecord $ascii.GetBytes($file) $sector $bytes.Length 0))
        $sector += [int][Math]::Ceiling($bytes.Length / 2048)
    }
    if ($records.Count -gt 2048) { throw 'Too many files for the CD.' }

    $volume = New-Object byte[] 2048
    for ($i = 8; $i -lt 72; $i++) { $volume[$i] = 32 }
    for ($i = 190; $i -lt 813; $i++) { $volume[$i] = 32 }
    $volume[0] = 1
    $ascii.GetBytes('CD001').CopyTo($volume, 1)
    $volume[6] = 1
    $ascii.GetBytes('cidata').CopyTo($volume, 40)
    (Get-Both $sector 4).CopyTo($volume, 80)
    (Get-Both 1 2).CopyTo($volume, 120)
    (Get-Both 1 2).CopyTo($volume, 124)
    (Get-Both 2048 2).CopyTo($volume, 128)
    (Get-Both 10 4).CopyTo($volume, 132)
    $volume[140] = 18
    $volume[151] = 19
    (Get-DirectoryRecord ([byte[]]@(0)) $rootSector 2048 2).CopyTo($volume, 156)
    foreach ($at in 813, 830, 847, 864) { $ascii.GetBytes('0000000000000000').CopyTo($volume, $at) }
    $volume[881] = 1
    $end = New-Object byte[] 2048
    $end[0] = 255
    $ascii.GetBytes('CD001').CopyTo($end, 1)
    $end[6] = 1

    $stream = [IO.File]::Open($Path, 'CreateNew', 'Write', 'None')
    try {
        $stream.SetLength([long]$sector * 2048)
        $stream.Position = 16 * 2048
        $stream.Write($volume, 0, 2048)
        $stream.Write($end, 0, 2048)
        # The path tables: only the root, once in each byte order.
        $stream.Write([byte[]]@(1, 0, $rootSector, 0, 0, 0, 1, 0, 0, 0), 0, 10)
        $stream.Position = 19 * 2048
        $stream.Write([byte[]]@(1, 0, 0, 0, 0, $rootSector, 0, 1, 0, 0), 0, 10)
        $stream.Position = $rootSector * 2048
        $stream.Write($records.ToArray(), 0, $records.Count)
        $stream.Position = 21 * 2048
        foreach ($file in $names) {
            $stream.Write($contents[$file], 0, $contents[$file].Length)
            $stream.Position = [long][Math]::Ceiling($stream.Position / 2048) * 2048
        }
    } finally { $stream.Dispose() }
}

function Remove-Guest {
    if ($null -eq $script:guest) { return }
    $vm = Get-VM -Id $script:guest.Id
    if ($vm.State -ne 'Off') { Stop-VM -VM $vm -TurnOff -Force }
    Remove-VM -VM $vm -Force
    $script:guest = $null
}

# One boot in a new guest without a network card, until it has turned itself off. Returns what it wrote on its report disk.
function Invoke-Guest([string]$Work, [string]$Disk, [string]$Seed, [int]$Minutes) {
    $report = [IO.Path]::Combine($Work, 'report.vhd')
    Remove-Own $report
    # A fixed VHD is the plain contents of the disk and a footer, so the text can be read without mounting it.
    $null = New-VHD -Path $report -SizeBytes 4MB -Fixed
    try {
        $vm = New-VM -Name $VMName -Generation 2 -MemoryStartupBytes ($MemoryGB * 1GB) -NoVHD -Path $Work
        $script:guest = $vm
        Get-VMNetworkAdapter -VM $vm | Remove-VMNetworkAdapter
        Set-VM -VM $vm -ProcessorCount 2 -StaticMemory -AutomaticStartAction Nothing -AutomaticStopAction TurnOff -CheckpointType Disabled
        Add-VMHardDiskDrive -VM $vm -ControllerType SCSI -ControllerNumber 0 -ControllerLocation 0 -Path $Disk
        Add-VMHardDiskDrive -VM $vm -ControllerType SCSI -ControllerNumber 0 -ControllerLocation 1 -Path $report
        Add-VMDvdDrive -VM $vm -ControllerNumber 0 -ControllerLocation 2 -Path $Seed
        Set-VMFirmware -VM $vm -EnableSecureBoot On -SecureBootTemplate MicrosoftUEFICertificateAuthority `
            -FirstBootDevice (Get-VMHardDiskDrive -VM $vm | Where-Object Path -eq $Disk)
        if (@(Get-VMNetworkAdapter -VM $vm).Count -ne 0) { throw 'The temporary guest still has a network card.' }
        Start-VM -VM $vm
        $clock = [Diagnostics.Stopwatch]::StartNew()
        while ((Get-VM -Id $vm.Id).State -ne 'Off') {
            if ($clock.Elapsed.TotalMinutes -ge $Minutes) { throw "The guest did not turn itself off within $Minutes minutes." }
            Start-Sleep -Seconds 2
        }
        Write-Step ('  it turned itself off after {0:N0} seconds' -f $clock.Elapsed.TotalSeconds)
    } finally { Remove-Guest }
    $bytes = New-Object byte[] 65536
    $stream = [IO.File]::Open($report, 'Open', 'Read', 'ReadWrite')
    try { $null = $stream.Read($bytes, 0, $bytes.Length) } finally { $stream.Dispose() }
    return [Text.Encoding]::ASCII.GetString($bytes).TrimEnd([char]0)
}

function Assert-Report([string]$Report, [string]$Wanted) {
    if ($Report.Split("`n")[0] -cne "PC-RUN-IMAGE $Wanted") {
        Write-Host $Report
        throw "The guest did not report '$Wanted'. What it wrote is above; nothing there means that it did not get that far."
    }
}

$Folder = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Folder)
$base = [IO.Path]::Combine($Folder, 'base.vhdx')
$downloads = [IO.Path]::Combine($Folder, 'download')
$work = [IO.Path]::Combine($Folder, "build-$id")

if ($Folder.StartsWith('\\')) { throw 'The folder has to be on a disk of this PC.' }
if (Test-Path -LiteralPath $base) { throw "$base exists already. It is never overwritten: name another folder, or move it away first." }
$free = (New-Object IO.DriveInfo ([IO.Path]::GetPathRoot($Folder))).AvailableFreeSpace
if ($free -lt $freeNeeded) { throw ('{0:N0} GB are free on that disk, {1:N0} GB are needed.' -f ($free / 1GB), ($freeNeeded / 1GB)) }
$null = Get-VMHost
if (@(Get-VM | Where-Object Name -eq $VMName).Count -ne 0) { throw "A guest named $VMName exists already." }
if (Test-LinkedWay $Folder) { throw "$Folder is a link, or a folder on the way to it is one." }
# What an earlier try has downloaded counts only when nobody else could change it.
$used = @($Folder, $downloads) + @($ubuntu, $node | ForEach-Object { [IO.Path]::Combine($downloads, $_.Uri.Substring($_.Uri.LastIndexOf('/') + 1)) })
$open = Find-Open $used
if (!$open) {
    if (!(Test-Path -LiteralPath $Folder)) { New-ClosedFolder $Folder }
    if (!(Test-Path -LiteralPath $downloads)) { New-ClosedFolder $downloads }
    New-ClosedFolder $work
    $open = Find-Open ($used + $work)
}
if ($open) { throw "Other accounts of the PC own $open or may change it. Name a folder that does not exist yet: this script makes it closed to them." }

$done = $false
try {
    Write-Step 'Downloads and their SHA-256'
    $archive = Get-Download $ubuntu $downloads $work
    $nodeArchive = Get-Download $node $downloads $work

    Write-Step "Unpacking Ubuntu's disk (30 GB for some minutes)"
    $unpacked = [IO.Path]::Combine($work, 'unpacked')
    $null = New-Item -ItemType Directory -Path $unpacked
    Invoke-Tool 'tar.exe' @('-xf', $archive, '-C', $unpacked)
    $disks = @([IO.Directory]::GetFiles($unpacked, '*.vhd'))
    if ($disks.Count -ne 1) { throw "$($disks.Count) disks in Ubuntu's archive, expected one." }
    Remove-Holes $disks[0]
    Set-Datasource $disks[0]
    $disk = [IO.Path]::Combine($work, 'base.vhdx')
    # 1 MB blocks: Microsoft's advice for ext4 on a growing disk.
    Convert-VHD -Path $disks[0] -DestinationPath $disk -VHDType Dynamic -BlockSizeBytes 1MB
    Remove-Own $unpacked

    Write-Step 'First boot: the guest sets itself up, without a network'
    $seed = [IO.Path]::Combine($work, 'setup.iso')
    New-SeedCd $seed @{
        'meta-data'      = [IO.Path]::Combine($PSScriptRoot, 'meta-data')
        'user-data'      = [IO.Path]::Combine($PSScriptRoot, 'user-data')
        'provision.sh'   = [IO.Path]::Combine($PSScriptRoot, 'provision.sh')
        'pc-run.service' = [IO.Path]::Combine($PSScriptRoot, 'pc-run.service')
        'pc-run.target'  = [IO.Path]::Combine($PSScriptRoot, 'pc-run.target')
        'node.tar.xz'    = $nodeArchive
    }
    Assert-Report (Invoke-Guest $work $disk $seed 20) 'built'

    Write-Step 'Second boot: the proof, on a throwaway child of the finished image'
    (Get-Item -LiteralPath $disk).IsReadOnly = $true
    $seed = [IO.Path]::Combine($work, 'proof.iso')
    New-SeedCd $seed @{ 'launch.sh' = [IO.Path]::Combine($PSScriptRoot, 'check.sh') }
    $child = [IO.Path]::Combine($work, 'child.vhdx')
    $null = New-VHD -Path $child -ParentPath $disk -Differencing
    $report = Invoke-Guest $work $child $seed 5
    Assert-Report $report 'proven'
    Write-Host $report
    Remove-Own $child

    # Moving never replaces a file that has appeared in the meantime.
    [IO.File]::Move($disk, $base)
    $done = $true
} finally {
    Remove-Guest
    if ($done -or !$KeepFailed) { Remove-Own $work }
}
Remove-Own $archive
Remove-Own $nodeArchive
if (@([IO.Directory]::GetFileSystemEntries($downloads)).Count -eq 0) { Remove-Own $downloads }
Write-Step ('Done: {0}, {1:N1} GB' -f $base, ((Get-Item -LiteralPath $base).Length / 1GB))
