# Who may write into our folder, the image and the folders on the way: the functions of host.ps1 that decide it.
# On Windows also with real access lists below the temporary folder. And how large the guest gets. No Hyper-V.   powershell -File test_host.ps1
$ErrorActionPreference = 'Stop'
$source = [IO.Path]::Combine($PSScriptRoot, 'host.ps1')
$errors = $null
$tree = [Management.Automation.Language.Parser]::ParseFile($source, [ref]$null, [ref]$errors)
foreach ($one in $errors) { throw "host.ps1, line $($one.Extent.StartLineNumber): $($one.Message)" }
$wanted = @('Test-Link', 'Test-LinkedWay', 'Get-Rights', 'Test-Trusted', 'Test-Open', 'Find-Open', 'Test-OpenInside', 'New-ClosedFolder', 'Get-GuestSize', 'Get-Missing',
    'Get-ProjectLayers', 'Remove-ProjectLayers', 'Clear-Uploads', 'Clear-Scripts', 'New-Relay', 'Test-NewRelay', 'Get-LayerPath', 'Save-Layer')
foreach ($part in $tree.EndBlock.Statements) {
    if (($part -is [Management.Automation.Language.FunctionDefinitionAst] -and $wanted -contains $part.Name) -or
        $part.Extent.Text -cmatch '\A\$(writing|replacing) =') { . ([scriptblock]::Create($part.Extent.Text.Replace('@FORGET@', 'shop').Replace('@UPLOAD@', 'now'))) }
}
$global:failed = 0
function Check([string]$What, $Found, $Expected) {
    if ("$Found" -cne "$Expected") { $global:failed++; Write-Output "WRONG  $What`: '$Found' instead of '$Expected'" } else { Write-Output "ok     $What" }
}

$memorySmallest, $memoryLargest, $memoryReserve = 5GB, 8GB, 4GB
# Free memory, free commit limit, what of it may be used beyond the memory, a neighbour's memory: the guest's size.
foreach ($case in @(@(9, 90, 0, 0, 5), @(10.9, 90, 0, 0, 6), @(12, 90, 0, 0, 8), @(60, 90, 0, 0, 8), @(18, 90, 0, 12, 6), @(9, 90, 0, 12, 5),
                    @(60, 10, 0, 0, 6), @(60, 8, 3, 0, 7), @(60, 18, 3, 12, 6), @(60, 14, 3, 12, 5))) {
    $commitLess, $memoryNeighbour = ($case[2] * 1GB), ($case[3] * 1GB)
    Check "the guest's GB with $($case -join ', ')" ((Get-GuestSize ($case[0] * 1GB) ($case[1] * 1GB)) / 1GB) $case[4]
}

# What --check says of a PC, with a stand-in for all that it looks at: each step is missing once, in their order.
& {
    $there = @{}
    $root, $image = 'the folder', 'the image'
    function Get-Command { if ($there.hyperv) { 'Get-VM' } }
    function Get-Service { if ($there.denied) { throw 'access is denied' }; if ($there.service) { [pscustomobject]@{ Status = 'Running' } } }
    function Get-VM { if (!$there.rights) { throw 'not allowed' } }
    function Test-LinkedWay { return !$there.link }
    function Find-Open { if (!$there.open) { 'C:\x' } }
    function Test-Path { param($LiteralPath) if ($LiteralPath -ceq $image) { return [bool]$there.image }; return [bool]$there.setup }
    function Test-Foreign { return !$there.foreign }
    function Get-Guest { if ($there.guest) { 'ours' } }
    function Get-FileHash { return @{ Hash = $(if ($there.relay) { '@DIGEST@' } else { 'older' }) } }
    foreach ($step in @('hyperv', 'service', 'rights', 'link', 'open', 'setup', 'foreign', 'guest', 'image', 'relay')) {
        Check "--check, without $step" (Get-Missing).missing $(if ($step -ceq 'guest') { 'setup' } else { $step })
        $there[$step] = $true
    }
    Check '--check, with all of it' (Get-Missing).missing ''
    $there.denied = $true
    Check '--check, by an account that may not ask for services' (Get-Missing).missing ''
    $there.rights = $false
    Check '--check, by one that may not manage Hyper-V either' (Get-Missing).missing 'rights'
}

# --forget takes the layers of one project and no file with a name that only begins like it.
$layerFolder = [IO.Path]::Combine([IO.Path]::GetTempPath(), 'pc-run-layers-' + [guid]::NewGuid().ToString('n'))
Check 'layers, before there is a folder' (@(Get-ProjectLayers).Count) 0
$null = New-Item -ItemType Directory -Path $layerFolder
try {
    $ours = @('shop-0123456789abcdef.vhd', 'shop-fedcba9876543210.vhd')
    $others = @('shop-two-0123456789abcdef.vhd', 'shop-0123456789abcdef-0123456789abcdef.vhd', 'shop-0123456789ABCDEF0.vhd', 'shop-notes.vhd', 'my-shop-0123456789abcdef.vhd')
    foreach ($file in $ours + $others) {
        Set-Content -LiteralPath ([IO.Path]::Combine($layerFolder, $file)) 'x'
        (Get-Item -LiteralPath ([IO.Path]::Combine($layerFolder, $file))).IsReadOnly = $true
    }
    Check 'layers of the project' ((@(Get-ProjectLayers) | ForEach-Object { [IO.Path]::GetFileName($_) } | Sort-Object) -join ' ') ($ours -join ' ')
    Check 'nothing is left of them' (@(Remove-ProjectLayers).Count) 0
    Check 'the others stay' ((Get-ChildItem -LiteralPath $layerFolder | ForEach-Object Name | Sort-Object) -join ' ') (($others | Sort-Object) -join ' ')
} finally {
    Get-ChildItem -LiteralPath $layerFolder | ForEach-Object { $_.IsReadOnly = $false }
    Remove-Item -Recurse -Force -LiteralPath $layerFolder
}

# The relay gets its name only when it is whole.
if ($PSVersionTable.PSEdition -ne 'Core') {
    & {
        function Stop-Relay {}
        $root = [IO.Path]::Combine([IO.Path]::GetTempPath(), 'pc-run-relay-' + [guid]::NewGuid().ToString('n'))
        $relay = [IO.Path]::Combine($root, 'pc-run-relay.exe')
        $null = [IO.Directory]::CreateDirectory($root)
        try {
            Set-Content -LiteralPath ([IO.Path]::Combine($root, 'relay.cs')) 'class A { static int Main() { return 7; } }'
            Set-Content -LiteralPath ([IO.Path]::Combine($root, 'pc-run-relay-new.exe')) 'half a program'
            Check 'half a relay is none' (Test-NewRelay) 'True'
            New-Relay
            Check 'the relay is there, and nothing half' ((Get-ChildItem -LiteralPath $root | ForEach-Object Name | Sort-Object) -join ' ') 'pc-run-relay.exe relay.cs'
            Check 'it is not built again' (Test-NewRelay) 'False'
            & $relay
            Check 'it runs under its own name' $LASTEXITCODE 7
        } finally { Remove-Item -Recurse -Force -LiteralPath $root }
    }
}

# The versions of host.ps1 that pc-run brought: old ones go, --remove takes all of them, and what is not ours stays.
$scripts = [IO.Path]::Combine([IO.Path]::GetTempPath(), 'pc-run-scripts-' + [guid]::NewGuid().ToString('n'))
$null = [IO.Directory]::CreateDirectory($scripts)
try {
    $put = { param($Name, $Days) $file = [IO.Path]::Combine($scripts, $Name); Set-Content -LiteralPath $file 'x'; (Get-Item -LiteralPath $file).LastWriteTimeUtc = [DateTime]::UtcNow.AddDays(-$Days) }
    $names = { (Get-ChildItem -LiteralPath $scripts | ForEach-Object { $_.Name.Substring(0, 6) } | Sort-Object) -join ' ' }
    & $put ('host-' + 'a' * 64 + '.ps1') 6; & $put ('host-' + 'b' * 64 + '.ps1') 8; & $put 'host-mine.ps1' 9
    & $put ('upload-pcr-' + '1' * 16 + '.ps1') 0; & $put ('upload-pcr-' + '2' * 16 + '.ps1') 1; & $put ('busy-pcr-' + '1' * 16) 0; & $put ('busy-pcr-' + '2' * 16) 1
    Clear-Scripts $false
    Check 'old scripts go' (& $names) 'busy-p host-a host-m upload'
    Clear-Scripts $true
    Check 'with --remove all of ours go, and the folder stays for what is not ours' (& $names) 'host-m'
    Remove-Item -LiteralPath ([IO.Path]::Combine($scripts, 'host-mine.ps1'))
    & $put ('host-' + 'a' * 64 + '.ps1') 0
    Clear-Scripts $true
    Check 'the empty folder goes too' (Test-Path -LiteralPath $scripts) 'False'
    Clear-Scripts $true
} finally { if (Test-Path -LiteralPath $scripts) { Remove-Item -Recurse -Force -LiteralPath $scripts } }

# What a broken upload left goes: its own client asks with no sum, and a later one finds what is old.
$root = [IO.Path]::Combine([IO.Path]::GetTempPath(), 'pc-run-uploads-' + [guid]::NewGuid().ToString('n'))
$null = New-Item -ItemType Directory -Path $root
try {
    $layerFolder, $layers = [IO.Path]::Combine($root, 'layers'), @('shop-0123456789abcdef')
    foreach ($file in @('upload-now.vhd', 'upload-old.vhd', 'upload-other.iso', 'relay.cs')) { Set-Content -LiteralPath ([IO.Path]::Combine($root, $file)) 'x' }
    foreach ($file in @('upload-old.vhd', 'relay.cs')) { (Get-Item -LiteralPath ([IO.Path]::Combine($root, $file))).LastWriteTimeUtc = [DateTime]::UtcNow.AddMinutes(-16) }
    Check 'an upload that is not whole' (Save-Layer).status 'damaged'
    Check 'only a fresh upload of another client stays' ((Get-ChildItem -LiteralPath $root | ForEach-Object Name | Sort-Object) -join ' ') 'relay.cs upload-other.iso'
} finally { Remove-Item -Recurse -Force -LiteralPath $root }

# By its number, for an account that this PC does not know: icacls takes only those that have a name.
function Add-Rights([string]$Path, [string]$Who, [Security.AccessControl.FileSystemRights]$Rights) {
    $item = Get-Item -Force -LiteralPath $Path
    $acl = $item.GetAccessControl([Security.AccessControl.AccessControlSections]::Access)
    $acl.AddAccessRule((New-Object Security.AccessControl.FileSystemAccessRule (New-Object Security.Principal.SecurityIdentifier $Who), $Rights, 'Allow'))
    $item.SetAccessControl($acl)
}

function Invoke-Icacls {
    $ErrorActionPreference = 'Continue'  # what it writes to the error stream would end this before its exit code is seen
    $said = icacls.exe @args 2>&1
    if ($LASTEXITCODE -ne 0) { throw "icacls $args ended with $LASTEXITCODE`: $said" }
}

if ($env:OS -eq 'Windows_NT') {
    $top = [IO.Path]::Combine([IO.Path]::GetTempPath(), 'pc-run-test-' + [guid]::NewGuid().ToString('n'))
    $null = New-Item -ItemType Directory -Path $top
    try {
        $root = [IO.Path]::Combine($top, 'new', 'run')
        New-ClosedFolder $root
        $file = [IO.Path]::Combine($root, 'relay.cs')
        Set-Content -LiteralPath $file 'x'
        foreach ($path in @($root, [IO.Path]::GetDirectoryName($root), $file)) { Check "made by us: $path" (Test-Open $path) $false }
        Check 'nothing inside belongs to others' (Test-OpenInside) $false
        # The machines of Hyper-V, ours too, may neither read the key nor change the relay. The disks they get from Hyper-V itself.
        foreach ($path in @($root, [IO.Path]::GetDirectoryName($root), $file)) {
            Check "only this account, the system and the administrators: $path" (@((Get-Rights $path).rules | ForEach-Object { $_.who } |
                Where-Object { $_ -notin @([Security.Principal.WindowsIdentity]::GetCurrent().User.Value, 'S-1-5-18', 'S-1-5-32-544') }).Count) 0
        }
        # What Hyper-V adds to the folder of a machine and to its disks does not count as others.
        $machine = 'S-1-5-83-1-1-2-3-4'
        $hyperv = 'S-1-15-3-1024-2268835264-3721307629-241982045-173645152-1490879176-104643441-2915960892-1612460704'
        $disk = [IO.Path]::Combine($root, 'boot.vhdx')
        Set-Content -LiteralPath $disk 'x'
        Add-Rights $disk $machine 'Read, Write'
        Add-Rights $disk $hyperv 'FullControl'
        # Else the next check would say nothing.
        foreach ($who in @($machine, $hyperv)) {
            Check "the list has the right to write for $who" (@((Get-Rights $disk).rules | Where-Object { $_.who -ceq $who -and ($_.rights -band $writing) }).Count) 1
        }
        Check 'a disk with the rights of its machine' (Test-OpenInside) $false
        # Each of the two passes only by its own exception in Test-Trusted: without it the disk is open.
        $trusted = [string]($tree.EndBlock.Statements | Where-Object { $_ -is [Management.Automation.Language.FunctionDefinitionAst] -and $_.Name -eq 'Test-Trusted' }).Extent.Text
        foreach ($exception in @($hyperv, 'S-1-5-83-')) {
            & {
                $without = $trusted.Replace("'$exception'", "'S-1-0-0'")
                Check "the check has an exception for $exception" ($without -cne $trusted) $true
                . ([scriptblock]::Create($without))
                Check "without the exception for $exception" (Test-OpenInside) $true
            }
        }
        Check 'and with both again' (Test-OpenInside) $false
        # They excuse nobody else.
        $shared = [IO.Path]::Combine($root, 'work.vhdx')
        Set-Content -LiteralPath $shared 'x'
        Add-Rights $shared $hyperv 'FullControl'
        Check 'the entry of Hyper-V alone' (Test-Open $shared) $false
        Add-Rights $shared 'S-1-1-0' 'Write'
        Check 'the entry of Hyper-V, and everybody may write' (Test-Open $shared) $true
        Check 'the same, found inside the folder' (Test-OpenInside) $true
        Remove-Item -LiteralPath $shared
        Check 'without that file' (Test-OpenInside) $false
        Check 'and the machine has no more than that disk' (@((Get-Rights $file).rules | Where-Object { $_.who.StartsWith('S-1-5-83-') }).Count) 0
        Invoke-Icacls $file /grant '*S-1-5-11:(M)'
        Check 'a file inside that others may change' (Test-OpenInside) $true
        Invoke-Icacls $file /remove '*S-1-5-11'
        # Entries that only new files will get count for our own folder, and not for one on the way to it.
        Invoke-Icacls $root /grant '*S-1-3-0:(OI)(CI)(IO)(F)'
        Check 'whoever makes a file later owns it' (Test-Open $root) $false
        Invoke-Icacls $root /grant '*S-1-5-11:(OI)(CI)(IO)(M)'
        Check 'others could change later files' (Test-Open $root) $true
        Invoke-Icacls $root /remove '*S-1-5-11'
        Check 'and no more' (Test-Open $root) $false
        $way = [IO.Path]::GetDirectoryName($root)
        Invoke-Icacls $way /grant '*S-1-5-11:(OI)(CI)(IO)(M)'
        Check 'the same on the way to our folder' (Test-Open $way $replacing) $false
        Invoke-Icacls $way /remove '*S-1-5-11'
        Invoke-Icacls $root /grant '*S-1-5-11:(RX)'
        Check 'others may read' (Test-Open $root) $false
        Invoke-Icacls $root /grant '*S-1-5-11:(OI)(CI)(M)'
        Check 'others may change the folder' (Test-Open $root) $true
        $free = [IO.Path]::Combine($top, 'free')
        $null = New-Item -ItemType Directory -Path $free
        Invoke-Icacls $free /setowner '*S-1-5-32-545'
        Check 'somebody else owns it' (Test-Open $free) $true
        Invoke-Icacls $free /setowner '*S-1-5-32-544'
    } finally { Remove-Item -Recurse -Force -LiteralPath $top }
} else {
    # The access lists of a PC as a table: path -> owner, then who:rights. Folders are real, below /tmp.
    $me = '1000'
    function Test-Trusted([string]$Who) { return $Who -in @($me, 'S-1-5-18', 'S-1-5-32-544', 'S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464') -or $Who.StartsWith('S-1-5-83-') }
    $top = '/tmp/pc-run-test'
    $table = @{}
    function Get-Rights([string]$Path, [bool]$Later) {
        $item = $table[$Path]
        if (!$item) { $item = @('S-1-5-18') }
        return @{ owner = $item[0]; rules = @($item | Select-Object -Skip 1 | ForEach-Object { $part = $_ -split ':'; @{ who = $part[0]; rights = [int]$part[1] } }) }
    }
    $modify, $full, $read, $makeFolders, $users = 0x301BF, 0x1F01FF, 0x1200A9, 4, 'S-1-5-11'
    foreach ($folder in @('own/run', 'own/images')) { $null = New-Item -Force -ItemType Directory -Path "$top/$folder" }
    Set-Content -LiteralPath "$top/own/images/u.vhdx" 'x'
    Set-Content -LiteralPath "$top/own/run/relay.cs" 'x'
    $root, $image = "$top/own/run", "$top/own/images/u.vhdx"
    Check 'everything is ours' (Find-Open @($root, $image)) ''
    $cases = @(
        @('others may read everything', "$top/own/run", @($me, "${users}:$read"), ''),
        @('new folders beside ours', "$top", @('S-1-5-32-544', "${users}:$makeFolders"), ''),
        @('the drive itself, with the usual rights of a second disk', '/', @('S-1-5-18', "${users}:$modify"), ''),
        @('the drive itself, with the right to delete what is on it', '/', @('S-1-5-18', "${users}:64"), '/'),
        @('others may change our folder', "$top/own/run", @($me, "${users}:$modify"), "$top/own/run"),
        @('others may only add files to our folder', "$top/own/run", @($me, "${users}:2"), "$top/own/run"),
        @('another account made our folder first', "$top/own/run", @('S-1-5-21-1', "${me}:$full"), "$top/own/run"),
        @('another account owns the image', "$top/own/images/u.vhdx", @('S-1-5-21-1'), "$top/own/images/u.vhdx"),
        @('others may write to the image', "$top/own/images/u.vhdx", @($me, "${users}:$modify"), "$top/own/images/u.vhdx"),
        @('a machine of Hyper-V reads the image', "$top/own/images/u.vhdx", @($me, "S-1-5-83-1-5:$full"), ''),
        @('others may swap the folder of the image', "$top/own/images", @($me, "${users}:$modify"), "$top/own/images"),
        @('others may swap a folder on the way', "$top/own", @('S-1-5-32-544', "${users}:$modify"), "$top/own"),
        @('all rights in one bit', "$top/own", @($me, "${users}:$(0x10000000)"), "$top/own"),
        @('the owner stands for himself', "$top/own", @($me, "S-1-3-0:$full"), ''))
    foreach ($case in $cases) {
        $table = @{ $case[1] = $case[2] }
        Check $case[0] (Find-Open @($root, $image)) $case[3]
    }
    $table = @{ $image = @('S-1-5-21-1'); "$top/own/images" = @($me, "${users}:$modify") }
    Check 'an open image does not keep the folder from being removed' (Find-Open @($root)) ''
    $table = @{}
    Check 'inside, all ours' (Test-OpenInside) $false
    $table = @{ "$top/own/run/relay.cs" = @('S-1-5-21-1') }
    Check 'inside, a file of another account' (Test-OpenInside) $true
    Remove-Item -Recurse -Force -LiteralPath $top
}
if ($global:failed) { exit 1 }
