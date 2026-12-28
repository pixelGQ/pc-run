# The guest of pc-run on the PC: up, status, check, off, folder, setup, layer, layers, forget, remove. pc-run brings it here as a
# file under its hash and fills in the @names@ from its checked configuration when it runs. Touches only its own VM and its own folder; it reads the base
# image and never writes it.
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$ConfirmPreference = 'None'  # nobody is there to answer
$mode = '@MODE@'
$seed = '@SEED@'
$name = '@VM@'
$root = '@FOLDER@'
$drive = $root.Substring(0, 1)
$relayPort = '@RELAY@'
$guestPort = '@PORT@'
$listPort = if ('@LIST@' -cmatch '\A\d+\z') { '@LIST@' } else { '0' }  # a pc-run from before an update fills nothing in
$processors = [int]'@PROCESSORS@'
# The guest's size is chosen at each start, between these two: what is free, less what has to stay free. The relay counts
# in the same way.
$memorySmallest = [int64]'@MEMORY@' * 1GB
$memoryLargest = [int64]'@MEMORY_MOST@' * 1GB
# Stays free for the owner after the guest took its memory. Of Windows' commit limit another amount stays free.
$memoryReserve = [int64]'@MEMORY_FREE@' * 1GB
$commitLess = $memoryReserve - [int64]'@COMMIT_FREE@' * 1GB
# On the disk: what the neighbours want to find, and as much as our two disks can grow to.
$diskReserve = [int64]'@DISK_FREE@' * 1GB
# The largest work disk that launch.sh on this boot CD takes, or 0 when the CD is from before there were two sizes.
$workLargest = if ('@WORK@' -cmatch '\A\d+\z') { [int64]'@WORK@' * 1GB } else { 0 }  # a pc-run from before an update, still in the queue, fills nothing in
# Other VMs that go first. One with a folder announces its start by a new file there, and then wants to find this much
# memory. Only file names are read. The relay gets the same list.
$neighbourList = '@NEIGHBOURS@'
$neighbours = @($neighbourList.Split(';') | Where-Object { $_ } | ForEach-Object {
    $part = $_.Split('|')
    @{ vm = $part[0]; folder = $part[1]; files = $part[2]; memory = [int64]$part[3] * 1GB } })
$neighbourNames = @($neighbours | ForEach-Object { $_.vm })
# A guest above the smallest size leaves what the largest neighbour wants to find.
$memoryNeighbour = [int64](@(0) + @($neighbours | ForEach-Object { $_.memory }) | Measure-Object -Maximum).Maximum
$image = '@IMAGE@'
# Where pc-run brings this script, in the profile of the account: also before there is a $root.
$scripts = [IO.Path]::Combine([Environment]::GetFolderPath('UserProfile'), '.pc-run')
$boot = [IO.Path]::Combine($root, 'boot.vhdx')
$work = [IO.Path]::Combine($root, 'work.vhdx')
$vmid = [IO.Path]::Combine($root, 'vmid')
# For the relay: the MB that the guest was started with.
$sizeFile = [IO.Path]::Combine($root, 'guest-memory')
$relay = [IO.Path]::Combine($root, 'pc-run-relay.exe')
# A neighbour, or the relay for it, leaves this mark when it turned the guest off for its memory.
$hold = [IO.Path]::Combine($root, 'hold')
$seedPath = [IO.Path]::Combine($root, "seed-$seed.iso")
# The projects' packages, one read-only file each. The guest gets a child disk of each, thrown away with it.
$layerFolder = [IO.Path]::Combine($root, 'layers')
$layers = @('@LAYERS@'.Split(',') | Where-Object { $_ -cmatch '\A[a-z][a-z0-9-]{0,30}-[0-9a-f]{16}\z' })
$answer = @{ status = 'error' }

function Test-Link([string]$Path) {
    return [bool]((Get-Item -Force -LiteralPath $Path).Attributes -band [IO.FileAttributes]::ReparsePoint)
}

# A link on the way to a folder would lead somewhere else than the configuration says.
function Test-LinkedWay([string]$Path) {
    for (; $Path; $Path = [IO.Path]::GetDirectoryName($Path)) { if ((Test-Path -LiteralPath $Path) -and (Test-Link $Path)) { return $true } }
    return $false
}

# Only the VM that setup made is ours, whatever else has its name.
function Get-Guest {
    if (!(Test-Path -LiteralPath $vmid)) { return }
    $ours = [IO.File]::ReadAllText($vmid).Trim()
    Get-VM | Where-Object { $_.Name -eq $name -and [string]$_.Id -eq $ours }
}

# The folder and the VM's name are settings, and remove deletes both: a VM of that name that is not ours, or a folder
# with other files in it that setup has never finished, stays untouched.
function Test-Foreign {
    if (@(Get-VM | Where-Object Name -eq $name).Count -ne @(Get-Guest).Count) { return $true }
    if (@(Get-Guest).Count -ne 0) { return $false }
    $own = '\A(relay\.cs|pc-run-relay(-new)?\.exe|vmid|key|up\.lock|hold|guest-memory|layers|(boot|work)\.vhdx|(seed|upload|layer)-.*|' + $name + ')\z'
    return @(Get-ChildItem -Force -LiteralPath $root | Where-Object Name -notmatch $own).Count -ne 0
}

# --- Who else may write. Below C:\ every account of the PC may by default, and what lies in our folder or in the base
# image runs with this account's rights or reads the key. Rights are compared as numbers of FileSystemRights.
$writing = 0x500D0156       # any way to change a file or folder, its rights or its owner
$replacing = 0x100D0040     # of a folder on the way: to delete or rename it or what lies in it; new neighbours do no harm

function Get-Rights([string]$Path, [bool]$Later) {
    $sid = [Security.Principal.SecurityIdentifier]
    $acl = (Get-Item -Force -LiteralPath $Path).GetAccessControl([Security.AccessControl.AccessControlSections]'Owner, Access')
    return @{ owner = $acl.GetOwner($sid).Value; rules = @($acl.GetAccessRules($true, $true, $sid) | Where-Object {
        $_.AccessControlType -eq 'Allow' -and ($Later -or !($_.PropagationFlags -band [Security.AccessControl.PropagationFlags]::InheritOnly))
    } | ForEach-Object { @{ who = $_.IdentityReference.Value; rights = [int]$_.FileSystemRights } }) }
}

# This account, the system, the administrators, Windows' own installer (it owns C:\), and Hyper-V's machines, which have
# to open the disks: S-1-5-83-0 is all of them, a longer number is one. S-1-15-3-... is what Hyper-V adds beside them for the
# processes in which it runs them; by itself it opens nothing to anybody.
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

# The first of these paths and the folders on the way to them that somebody else owns or can change, or nothing.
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

# What was there before the folder was closed can still belong to somebody else.
function Test-OpenInside {
    foreach ($item in @(Get-ChildItem -Recurse -Force -LiteralPath $root)) {
        if ((Test-Link $item.FullName) -or (Test-Open $item.FullName)) { return $true }
    }
    return $false
}

# Closed from its first moment, and so are the folders on the way that are missing. Hyper-V's machines get nothing here: the relay and
# the key are not theirs. Hyper-V itself lets a machine open each disk that it is given, and all of them read a disk with children.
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

# One start at a time. The file stays; only an open handle locks it.
function Open-StartLock {
    $clock = [Diagnostics.Stopwatch]::StartNew()
    while ($true) {
        try {
            return [IO.File]::Open([IO.Path]::Combine($root, 'up.lock'), 'OpenOrCreate', 'ReadWrite', 'None')
        } catch {
            if ($clock.Elapsed.TotalSeconds -ge 40) { throw }
            Start-Sleep -Milliseconds 300
        }
    }
}

function Get-LayerDisks { return [IO.Directory]::GetFiles($root, 'layer-*.vhd') }

# What makes the guest a sandbox: no network card, no serial pipe, one of our sizes, only our disks.
function Test-Guest($Machine) {
    $paths = @(Get-VMHardDiskDrive -VM $Machine | ForEach-Object Path)
    return ($Machine.ProcessorCount -eq $processors -and !$Machine.DynamicMemoryEnabled -and
        $Machine.MemoryStartup -ge $memorySmallest -and $Machine.MemoryStartup -le $memoryLargest -and
        $Machine.AutomaticStartAction -eq 'Nothing' -and
        $Machine.AutomaticStopAction -eq 'TurnOff' -and @(Get-VMNetworkAdapter -VM $Machine).Count -eq 0 -and
        @(Get-VMComPort -VM $Machine | Where-Object Path).Count -eq 0 -and
        @($paths | Where-Object { @($boot, $work) -notcontains $_ -and @(Get-LayerDisks) -notcontains $_ }).Count -eq 0)
}

function Invoke-Again([scriptblock]$Step) {
    for ($try = 1; $true; $try++) {
        try { & $Step; return } catch {
            if ($try -ge 5) { throw }
            Start-Sleep -Seconds 2
        }
    }
}

# Ours by its whole path: any program can have that name.
function Get-Relay { Get-Process | Where-Object { $_.Name -eq 'pc-run-relay' -and $_.Path -eq $relay } }

# The relay outlives this ssh session, so the system starts it and not this shell.
function Start-Relay {
    if (@(Get-Relay).Count -ne 0) { return }
    $command = '"' + $relay + '" ' + $relayPort + ' ' + $guestPort +
        ' @MEMORY@ @MEMORY_MOST@ @MEMORY_FREE@ @COMMIT_FREE@ "' + $neighbourList + '" ' + $listPort
    $null = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{ CommandLine = $command }
}

function Stop-Relay { Get-Relay | Stop-Process -Force }

# The most memory that a neighbour wants which has just announced its start, or 0.
function Get-NeighbourMemory {
    $wanted = [int64]0
    foreach ($neighbour in $neighbours) {
        if (!$neighbour.folder -or !(Test-Path -LiteralPath $neighbour.folder)) { continue }
        foreach ($file in [IO.Directory]::GetFiles($neighbour.folder, $neighbour.files)) {
            if ([IO.File]::GetLastWriteTimeUtc($file) -gt [DateTime]::UtcNow.AddMinutes(-15) -and $neighbour.memory -gt $wanted) {
                $wanted = $neighbour.memory
            }
        }
    }
    return $wanted
}

# What a broken connection left. Another client's upload may still be on its way.
function Clear-Uploads {
    foreach ($file in [IO.Directory]::GetFiles($root, 'upload-*')) {
        if ([IO.File]::GetLastWriteTimeUtc($file) -lt [DateTime]::UtcNow.AddMinutes(-15)) {
            try { Remove-Item -LiteralPath $file } catch {}
        }
    }
}

# Uploads that nobody waits for, and versions of this script that came more than a week ago: one that is still in use comes again
# with the next command. With $All, for --remove, every one of them and the folder, unless something else lies in it.
function Clear-Scripts([bool]$All) {
    if (!(Test-Path -LiteralPath $scripts) -or (Test-Link $scripts)) { return }
    foreach ($file in [IO.Directory]::GetFiles($scripts)) {
        $age = [DateTime]::UtcNow - [IO.File]::GetLastWriteTimeUtc($file)
        $part = [IO.Path]::GetFileName($file)
        if (($part -cmatch '\Ahost-[0-9a-f]{64}\.ps1\z' -and ($All -or $age.TotalDays -gt 7)) -or
            ($part -cmatch '\A(upload-pcr-[0-9a-f]{16}\.ps1|busy-pcr-[0-9a-f]{16})\z' -and ($All -or $age.TotalMinutes -gt 15))) {
            try { Remove-Item -LiteralPath $file } catch {}
        }
    }
    if ($All) { try { [IO.Directory]::Delete($scripts) } catch {} }
}

# Only our own files, and only while our guest is off.
function Clear-Leftovers($Machine) {
    # Hyper-V can hold a disk for some seconds after the guest stopped.
    Get-VMHardDiskDrive -VM $Machine | Remove-VMHardDiskDrive
    Invoke-Again { foreach ($path in @($boot, $work) + @(Get-LayerDisks)) { if (Test-Path -LiteralPath $path) { Remove-Item -LiteralPath $path } } }
    Clear-Uploads
    Clear-Scripts $false
}

# Whether setup has brought a relay that is not built yet.
function Test-NewRelay {
    return !(Test-Path -LiteralPath $relay) -or
        [IO.File]::GetLastWriteTimeUtc([IO.Path]::Combine($root, 'relay.cs')) -gt [IO.File]::GetLastWriteTimeUtc($relay)
}

function Get-LayerPath([string]$Layer) { return [IO.Path]::Combine($layerFolder, "$Layer.vhd") }

# A layer that is missing or broken costs only its own project's jobs: the agent refuses them, and the others run.
function Add-LayerDisks($Machine) {
    $location = 3
    foreach ($layer in $layers) {
        try {
            $file = Get-LayerPath $layer
            if (!(Test-Path -LiteralPath $file) -or (Test-Link $layerFolder) -or (Test-Link $file)) { continue }
            $disk = [IO.Path]::Combine($root, "layer-$layer.vhd")
            $null = New-VHD -Path $disk -ParentPath $file -Differencing
            Add-VMHardDiskDrive -VM $Machine -ControllerType SCSI -ControllerNumber 0 -ControllerLocation $location -Path $disk
            $location++
            # Older packages of the same project: no guest uses them now.
            foreach ($old in [IO.Directory]::GetFiles($layerFolder, $layer.Substring(0, $layer.Length - 16) + '*.vhd')) {
                $same = [IO.Path]::GetFileNameWithoutExtension($old).Length -eq $layer.Length
                if ($same -and [IO.File]::GetLastWriteTimeUtc($old) -lt [IO.File]::GetLastWriteTimeUtc($file)) {
                    (Get-Item -LiteralPath $old).IsReadOnly = $false
                    Remove-Item -LiteralPath $old
                }
            }
        } catch {}
    }
}

# An upload gets its last name only when it arrived whole.
function Save-Layer {
    Clear-Uploads
    $whole = [IO.Path]::Combine($root, 'upload-@UPLOAD@.vhd')
    if ($layers.Count -ne 1 -or !(Test-Path -LiteralPath $whole)) { return @{ status = 'missing' } }
    if ((Get-FileHash -Algorithm SHA256 -LiteralPath $whole).Hash -ne '@DIGEST@') {
        Remove-Item -LiteralPath $whole
        return @{ status = 'damaged' }
    }
    if (!(Test-Path -LiteralPath $layerFolder)) { $null = New-Item -ItemType Directory -Path $layerFolder }
    if (Test-Link $layerFolder) { return @{ status = 'configuration' } }
    $file = Get-LayerPath $layers[0]
    if (Test-Path -LiteralPath $file) { Remove-Item -LiteralPath $whole } else { Move-Item -LiteralPath $whole -Destination $file }
    (Get-Item -LiteralPath $file).IsReadOnly = $true
    return @{ status = 'ok'; disk = [math]::Round((Get-PSDrive $drive).Free / 1GB) }
}

# The layers of one project, whatever is in them: its name and 16 digits, as Save-Layer gave it. Another project's name can begin alike.
function Get-ProjectLayers {
    if ('@FORGET@' -cnotmatch '\A[a-z][a-z0-9-]{0,30}\z' -or !(Test-Path -LiteralPath $layerFolder) -or (Test-Link $layerFolder)) { return }
    foreach ($file in [IO.Directory]::GetFiles($layerFolder, '@FORGET@-*.vhd')) {
        if ([IO.Path]::GetFileName($file) -cmatch '\A@FORGET@-[0-9a-f]{16}\.vhd\z') { $file }
    }
}

# Deletes them. Hyper-V keeps one open that the running guest uses: it stays as it is, and its name comes back.
function Remove-ProjectLayers {
    foreach ($file in @(Get-ProjectLayers)) {
        try {
            (Get-Item -LiteralPath $file).IsReadOnly = $false
            Remove-Item -LiteralPath $file
        } catch {
            try { (Get-Item -LiteralPath $file).IsReadOnly = $true } catch {}
            [IO.Path]::GetFileName($file)
        }
    }
}

# Windows gives out no more than its commit limit (memory and page file). Programs reserve more than they use, so a
# guest can fail to start although much memory is free: what is shorter counts.
function Get-MemoryNow {
    $system = Get-CimInstance Win32_OperatingSystem
    return @{ memory = [double]$system.FreePhysicalMemory * 1KB; commit = [double]$system.FreeVirtualMemory * 1KB }
}

# For a neighbour: how much of the commit limit may be used up is our setting, not its.
function Get-FreeForNeighbour { $now = Get-MemoryNow; return [Math]::Min($now.memory, $now.commit) }

# In whole GB, from what is free of the memory and of the commit limit.
function Get-GuestSize([double]$Memory, [double]$Commit) {
    $size = [Math]::Min($Memory, $Commit + $commitLess) - $memoryReserve
    if ($memoryNeighbour) { $size = [Math]::Min($size, [Math]::Min($Memory, $Commit) - $memoryNeighbour) }
    $size = [Math]::Floor($size / 1GB) * 1GB
    return [long][Math]::Min($memoryLargest, [Math]::Max($memorySmallest, $size))
}

function Start-Guest {
    $vm = @(Get-Guest)
    if ($vm.Count -ne 1) { return @{ status = 'missing' } }
    $vm = $vm[0]
    if (!(Test-Path -LiteralPath $image) -or (Test-LinkedWay ([IO.Path]::GetDirectoryName($image)))) { return @{ status = 'image' } }
    # A new relay cuts every connection, so it comes when no guest runs.
    if ($vm.State -eq 'Off' -and (Test-NewRelay)) { New-Relay }
    Start-Relay
    if ($vm.State -eq 'Running') { return @{ status = 'running'; started = $false } }
    if ($vm.State -eq 'Saved') { Remove-VMSavedState -VM $vm }
    elseif ($vm.State -ne 'Off') { Stop-VM -VM $vm -TurnOff -Force }
    # The number changes with a new version of this script; only possible while the guest is off.
    if ($vm.ProcessorCount -ne $processors) { Set-VMProcessor -VM $vm -Count $processors; $vm = Get-VM -Id $vm.Id }
    if ($vm.MemoryStartup -lt $memorySmallest -or $vm.MemoryStartup -gt $memoryLargest) {
        Set-VMMemory -VM $vm -StartupBytes $memorySmallest
        $vm = Get-VM -Id $vm.Id
    }
    if (!(Test-Guest $vm)) { return @{ status = 'configuration' } }
    # Both disks are new at every start: nothing a job did outlives the guest. Before the check of the disk's
    # room, or a full disk would never get better.
    Clear-Leftovers $vm
    # The upload got its last name only when it was whole.
    if (!(Test-Path -LiteralPath $seedPath)) {
        $whole = [IO.Path]::Combine($root, 'upload-@UPLOAD@.iso')
        $key = [IO.Path]::Combine($root, 'upload-@UPLOAD@.key')
        if (!(Test-Path -LiteralPath $whole) -or !(Test-Path -LiteralPath $key)) { return @{ status = 'seed' } }
        # The relay reads the key from here; the agent has the same one from this CD.
        Move-Item -Force -LiteralPath $key -Destination ([IO.Path]::Combine($root, 'key'))
        Move-Item -LiteralPath $whole -Destination $seedPath
    }
    if ((Test-Path -LiteralPath $hold) -and
        (Get-Item -LiteralPath $hold).LastWriteTimeUtc -gt [DateTime]::UtcNow.AddSeconds(-60)) {
        return @{ status = 'hold' }
    }
    $free = Get-FreeForNeighbour
    # A neighbour that runs now gives its memory back before the next one starts; Windows needs some seconds for that.
    for ($try = 1; ($wanted = Get-NeighbourMemory) -and $free -lt $memorySmallest + $wanted; $try++) {
        if (@(Get-VM | Where-Object { $_.State -ne 'Off' -and $_.Name -in $neighbourNames }).Count) { break }
        if ($try -eq 5) { return @{ status = 'hold' } }
        Start-Sleep -Seconds 1
        $free = Get-FreeForNeighbour
    }
    $now = Get-MemoryNow
    $free = [Math]::Min($now.memory, $now.commit + $commitLess)
    if ($free -lt $memorySmallest + $memoryReserve) {
        $need = $memorySmallest + $memoryReserve
        if ($free -ge $now.memory) {
            return @{ status = 'memory'; short = 'memory'; free = [math]::Round($now.memory / 1GB, 1); need = $need / 1GB }
        }
        return @{ status = 'memory'; short = 'commit'; free = [math]::Round($now.commit / 1GB, 1); need = ($need - $commitLess) / 1GB }
    }
    $size = Get-GuestSize $now.memory $now.commit
    $room = (Get-PSDrive $drive).Free
    if ($room -lt $diskReserve) {
        return @{ status = 'disk'; free = [math]::Round($room / 1GB); need = $diskReserve / 1GB }
    }
    $null = New-VHD -Path $boot -ParentPath $image -Differencing
    # Large when that leaves the reserve nearly whole. Both sizes are known to launch.sh; it takes from the PC only what is written.
    $workSize = if ($workLargest -gt 12GB -and $room -ge $diskReserve + $workLargest - 12GB) { $workLargest } else { 12GB }
    $null = New-VHD -Path $work -SizeBytes $workSize -Dynamic
    Add-VMHardDiskDrive -VM $vm -ControllerType SCSI -ControllerNumber 0 -ControllerLocation 0 -Path $boot
    Add-VMHardDiskDrive -VM $vm -ControllerType SCSI -ControllerNumber 0 -ControllerLocation 1 -Path $work
    Add-LayerDisks $vm
    Set-VMFirmware -VM $vm -FirstBootDevice (Get-VMHardDiskDrive -VM $vm | Where-Object Path -eq $boot)
    Get-VMDvdDrive -VM $vm | Set-VMDvdDrive -Path $seedPath
    if ($vm.MemoryStartup -ne $size) { Set-VMMemory -VM $vm -StartupBytes $size }
    Invoke-Again { [IO.File]::WriteAllText($sizeFile, [string]($size / 1MB)) }
    # Windows can refuse the memory for some seconds while another guest starts or ends.
    Invoke-Again { if ((Get-VM -Id $vm.Id).State -eq 'Off') { Start-VM -VM $vm } }
    foreach ($file in [IO.Directory]::GetFiles($root, 'seed-*.iso')) {
        if ($file -ne $seedPath) { try { Remove-Item -LiteralPath $file } catch {} }
    }
    return @{ status = 'running'; started = $true }
}

function New-Guest {
    if (@(Get-Guest).Count -ne 0) { return @{ status = 'exists' } }
    # A folder of its own: Hyper-V lets all machines write into the one that it gets here.
    $place = [IO.Path]::Combine($root, $name)
    $null = [IO.Directory]::CreateDirectory($place)
    $vm = New-VM -Name $name -Generation 2 -MemoryStartupBytes $memorySmallest -NoVHD -Path $place
    [IO.File]::WriteAllText($vmid, [string]$vm.Id)  # first, so that --remove knows it when a later step fails
    Get-VMNetworkAdapter -VM $vm | Remove-VMNetworkAdapter
    Set-VM -VM $vm -ProcessorCount $processors -StaticMemory -AutomaticStartAction Nothing `
        -AutomaticStopAction TurnOff -CheckpointType Disabled
    # Below the owner's programs.
    Set-VMProcessor -VM $vm -RelativeWeight 1
    Set-VMFirmware -VM $vm -SecureBootTemplate MicrosoftUEFICertificateAuthority
    Add-VMDvdDrive -VM $vm -ControllerNumber 0 -ControllerLocation 2
    return @{ status = 'created' }
}

function New-Relay {
    Stop-Relay
    Start-Sleep -Milliseconds 500
    # Under another name until it is whole: a start can be ended in the middle, and half a program would count as a new one.
    $new = [IO.Path]::Combine($root, 'pc-run-relay-new.exe')
    foreach ($file in @($new, $relay)) { if (Test-Path -LiteralPath $file) { Remove-Item -LiteralPath $file } }
    Add-Type -Path ([IO.Path]::Combine($root, 'relay.cs')) -OutputType ConsoleApplication -OutputAssembly $new
    Move-Item -LiteralPath $new -Destination $relay
}

function Stop-Guest {
    $vm = @(Get-Guest)
    if ($vm.Count -ne 1) { return $null }
    if ($vm[0].State -ne 'Off') { Stop-VM -VM $vm[0] -TurnOff -Force }
    Clear-Leftovers $vm[0]
    return $vm[0]
}

function Remove-Guest {
    Stop-Relay
    $vm = Stop-Guest
    if ($null -ne $vm) { Remove-VM -VM $vm -Force }
}

# The first thing that a job would miss here, in the order in which it is put right, or nothing. Only looks.
function Get-Missing {
    if (!(Get-Command Get-VM -ErrorAction SilentlyContinue)) { return @{ missing = 'hyperv' } }
    # An account that is only in the group Hyper-V Administrators may not ask for services. Get-VM is what counts; only when it
    # fails the service can be the reason, and when that cannot be asked it is the rights.
    try { $null = Get-VM } catch {
        try {
            if ([string](Get-Service vmms -ErrorAction Stop).Status -ne 'Running') { return @{ missing = 'service' } }
        } catch {
            if ($_.FullyQualifiedErrorId -like 'NoServiceFoundForGivenName*') { return @{ missing = 'service' } }
        }
        return @{ missing = 'rights' }
    }
    if (Test-LinkedWay $root) { return @{ missing = 'link' } }
    $open = Find-Open @($root, $image)
    if ($open) { return @{ missing = 'open'; path = $open } }
    if (!(Test-Path -LiteralPath $root)) { return @{ missing = 'setup' } }
    if (Test-Foreign) { return @{ missing = 'foreign' } }
    $source = [IO.Path]::Combine($root, 'relay.cs')
    if (@(Get-Guest).Count -ne 1 -or !(Test-Path -LiteralPath $source)) { return @{ missing = 'setup' } }
    if (!(Test-Path -LiteralPath $image)) { return @{ missing = 'image' } }
    if ((Get-FileHash -Algorithm SHA256 -LiteralPath $source).Hash -ne '@DIGEST@') { return @{ missing = 'relay' } }
    return @{ missing = '' }
}

$lock = $null
try {
    $open = ''
    $checked = @($root, $image)
    if ($mode -cin @('remove', 'layers', 'forget')) { $checked = @($root) }  # these do not touch the image
    if ($mode -notin @('status', 'check', 'off') -and !(Test-LinkedWay $root)) { $open = Find-Open $checked }
    if ($mode -ceq 'folder' -and !$open -and !(Test-LinkedWay $root) -and !(Test-Path -LiteralPath $root)) {
        New-ClosedFolder $root
        $open = Find-Open $checked
    }
    if ($mode -ceq 'check') {
        $answer = Get-Missing
        $answer.status = 'ok'
    } elseif ($open) {
        $answer = @{ status = 'open'; path = $open }
    } elseif (!(Test-Path -LiteralPath $root) -or (Test-LinkedWay $root)) {
        $answer = @{ status = 'missing' }
    } elseif ($mode -ceq 'status') {
        $vm = @(Get-Guest)
        $state = 'missing'
        if ($vm.Count -eq 1) { $state = [string]$vm[0].State }
        $now = Get-MemoryNow
        $answer = @{ status = 'ok'; state = $state; free = [math]::Round($now.memory / 1GB, 1)
            disk = [math]::Round((Get-PSDrive $drive).Free / 1GB)
            others = @(Get-VM | Where-Object { $_.State -eq 'Running' -and $_.Name -ne $name } | ForEach-Object Name) }
        if ($state -eq 'Running') { $answer.size = [math]::Round($vm[0].MemoryAssigned / 1GB, 1) }
        if ($now.commit -lt $now.memory) { $answer.commit = [math]::Round($now.commit / 1GB, 1) }
    } else {
        try { $lock = Open-StartLock } catch [IO.IOException] { $lock = $null }
        if ($null -eq $lock) { $answer = @{ status = 'starting' } }
        elseif ($mode -ceq 'up' -and $seed -cmatch '\A[0-9a-f]{16}\z') { $answer = Start-Guest }
        elseif ($mode -cin @('folder', 'setup', 'remove') -and (Test-Foreign)) { $answer = @{ status = 'foreign' } }
        elseif ($mode -ceq 'folder') {
            $answer = @{ status = 'ok' }
            if (Test-OpenInside) { $answer = @{ status = 'open'; path = $root } }
        }
        elseif ($mode -ceq 'setup') {
            if (@(Get-VM | Where-Object { $_.Name -eq $name -and $_.State -ne 'Off' }).Count -eq 0) { New-Relay }
            $answer = New-Guest
        }
        elseif ($mode -ceq 'layer') { $answer = Save-Layer }
        elseif ($mode -ceq 'layers') {
            $files = @(Get-ProjectLayers | ForEach-Object { Get-Item -LiteralPath $_ })
            $answer = @{ status = 'ok'; layers = @($files | ForEach-Object { $_.Name + ', ' + [math]::Round($_.Length / 1MB) + ' MB' }) }
        }
        elseif ($mode -ceq 'forget') { $answer = @{ status = 'ok'; left = @(Remove-ProjectLayers) } }
        elseif ($mode -ceq 'off') {
            $null = Stop-Guest
            $answer = @{ status = 'ok' }
        } elseif ($mode -ceq 'remove') {
            Remove-Guest
            # The folder holds nothing but ours: the relay, the boot CDs, the machine's files, the start lock.
            $lock.Dispose()
            Invoke-Again { Remove-Item -Recurse -Force -LiteralPath $root }
            $answer = @{ status = 'ok' }
        }
    }
} catch {
    # Type and line only: messages are localised and may carry paths.
    $fault = $_.Exception
    while ($fault.InnerException) { $fault = $fault.InnerException }
    $answer = @{ status = 'error'; detail = $fault.GetType().Name; line = [int]$_.InvocationInfo.ScriptLineNumber }
} finally {
    if ($null -ne $lock) { $lock.Dispose() }
}
if ($mode -ceq 'remove' -and $answer.status -cin @('ok', 'missing')) { Clear-Scripts $true }
Write-Output ('PC-RUN ' + (ConvertTo-Json -Compress -InputObject $answer))
