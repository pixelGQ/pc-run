# The base image

`build-image.ps1` makes `base.vhdx` on the PC: Ubuntu's own 24.04 cloud image for Azure and Hyper-V, plus Node from nodejs.org, an account `runner` (1000:1000, no password) in `/home/runner`, and a boot unit that mounts the CD labelled `cidata` at `/run/pc-run-seed` and runs its `launch.sh`. Git, Python 3.12 and the kernel's modules are in Ubuntu's image already, so nothing is installed and the guest never has a network card, not even while it is built. Only Windows downloads, and it checks both files against the SHA-256 in the script.

## Needs

Windows 11 Pro with Hyper-V, an administrator's PowerShell, 45 GB free on the disk of the folder (2.4 GB stay in use), 2 GB of free memory, 860 MB of download. Expect 5 to 15 minutes, most of it the unpacking of a 30 GB disk, and the download on a slow line.

## Run

Copy this folder to the PC, to a place that only you can change, such as your own user folder. Open PowerShell as administrator in it:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\build-image.ps1 -Folder D:\pc-run-image
```

The folder is made when it is missing, closed to the other accounts of the PC. An existing one that another account owns or may change is refused, and so is one below a folder that others may rename: on most disks that is every folder made by hand directly below `D:\`. An existing `base.vhdx` in it stops the script at once. After a failure the temporary guest and its folder are gone and only `download` stays, for the next try; with `-KeepFailed` the folder `build-…` stays too. `-VMName` and `-MemoryGB` set the temporary guest's name and memory.

## Check

The script boots the finished image a second time, on a throwaway child disk, with a CD that brings [check.sh](check.sh), and accepts the image only when everything there is right. The end looks like this:

```
PC-RUN-IMAGE proven
ok    Ubuntu: Ubuntu 24.04.5 LTS, 7.0.0-1020-azure
...
ok    nothing failed
      seconds from the kernel's start to here: …
…  Done: D:\pc-run-image\base.vhdx, … GB
```

On Hyper-V no line may say "not on Hyper-V". Afterwards `Get-VM` shows no `pc-run-image-…`, and the folder holds only `base.vhdx`, read-only.

Without a PC: `python3 -IB image/test_image.py`; its first lines say how to run the PowerShell part.

## Renew

Take a newer `release-…` from <https://cloud-images.ubuntu.com/releases/noble/> or Node from <https://nodejs.org/dist/>, put its name and its sum from `SHA256SUMS` or `SHASUMS256.txt` into the first lines of `build-image.ps1`, and build into another folder. Child disks of the old image belong to the old file: switch over while no guest runs, then delete the old one.

## Undo

Delete the folder; `base.vhdx` is read-only, so with `Remove-Item -Recurse -Force`. If the PowerShell window was closed or the PC went off during a build, also remove the guest `pc-run-image-…` in Hyper-V Manager.

## How the first boot works

Ubuntu's image for Azure asks only Azure for its settings and ignores a CD. Before the first boot the script replaces the one line in it that says so, in place, and stops when it does not find it exactly once. Then cloud-init reads [user-data](user-data) from a CD and starts [provision.sh](provision.sh), which removes cloud-init, the ssh server, Azure's agent, snap and the automatic updates, masks all timers, makes [pc-run.target](pc-run.target) the only thing that boots, and deletes keys, logs and the machine's identity. How it went stands on a 4 MB disk that Windows reads as a file.

## Not proven

- More than two machines. The build ran whole, with both boots and every line `ok`, on a PC with Windows 11 Pro (24 December 2026: 3.5 minutes, 2.5 GB) and on Hyper-V of Windows Server 2025 (a small virtual machine of GitHub, 23 December 2026: 10 minutes, of which unpacking took 8, 2.4 GB).
- That the image gets security updates: it does not. It is offline; build a new one instead.
- Ubuntu's signature on its sums is not checked on the PC: the pinned sum takes its place.
