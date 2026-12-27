# Install

From nothing to the first job, in about half an hour. Most of it is one download and the build of a system image on the PC.

[Русский](ru/install.md)

1. [Prepare the PC](#1-prepare-the-pc): Hyper-V and ssh
2. [Prepare Linux](#2-prepare-linux): programs, and a login without a password
3. [Install pc-run](#3-install-pc-run)
4. [Make the virtual machine](#4-make-the-virtual-machine)
5. [Build its system image](#5-build-its-system-image)
6. [Run a first job](#6-run-a-first-job)

Lost? **`pc-run --check`** works from step 3 on. It names the first thing that is missing and the command that mends it. It only looks: all that it brings to the PC is its own script.

## 1. Prepare the PC

You need Windows 10 or 11, Pro or Enterprise (Home has no Hyper-V), 9 GB of free memory and 80 GB of free disk. We tried it on Windows 11 Pro.

Open PowerShell **as administrator** and turn on Hyper-V. The PC restarts:

```powershell
Enable-WindowsOptionalFeature -Online -FeatureName Microsoft-Hyper-V -All
```

After the restart, again as administrator, the ssh server, with PowerShell as its shell:

```powershell
Add-WindowsCapability -Online -Name OpenSSH.Server~~~~0.0.1.0
Set-Service sshd -StartupType Automatic
Start-Service sshd
New-ItemProperty -Force -PropertyType String -Path HKLM:\SOFTWARE\OpenSSH -Name DefaultShell -Value C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe
```

These commands follow Microsoft's pages on [Hyper-V](https://learn.microsoft.com/windows-server/virtualization/hyper-v/get-started/install-hyper-v) and [OpenSSH](https://learn.microsoft.com/windows-server/administration/openssh/openssh_install_firstuse). With `cmd.exe` as the shell nothing works.

## 2. Prepare Linux

The programs, on Ubuntu 24.04:

```sh
sudo apt-get install python3 git openssh-client libarchive13t64
```

Elsewhere: Python 3.9 or later at `/usr/bin/python3`, git 2.31 or later, `ssh`, `scp` and `libarchive.so.13`. For a project with packages also [Docker](https://docs.docker.com/engine/install/) and `squashfs-tools` 4.5 or later, `iproute2`, for pnpm `python3-yaml`, and for uv Python 3.11 or `python3-tomli`; `pc-run --check` names what is missing.

**A login without a password.** Make a key if you have none, and show its public half:

```sh
ssh-keygen -t ed25519
cat ~/.ssh/id_ed25519.pub
```

Put that line into a file on the PC. If your Windows account is an administrator, that is `C:\ProgramData\ssh\administrators_authorized_keys`; in PowerShell as administrator:

```powershell
Add-Content C:\ProgramData\ssh\administrators_authorized_keys 'ssh-ed25519 AAAA... the whole line'
icacls C:\ProgramData\ssh\administrators_authorized_keys /inheritance:r /grant "*S-1-5-32-544:F" /grant "*S-1-5-18:F"
```

For another account it is `.ssh\authorized_keys` in its user folder, and the account has to be in the group Hyper-V Administrators.

Give the PC a name in `~/.ssh/config` on Linux:

```
Host my-pc
    HostName 192.168.1.4
    User your-windows-name
```

Then log in once by hand, compare the key that it shows with the PC's own, and say yes:

```sh
ssh my-pc
```

After that `ssh -o BatchMode=yes my-pc exit` has to end without a question. If the PC sleeps when you need it, change its power settings: `pc-run` cannot wake it.

> **Know what you give away.** `pc-run` can do on the PC whatever that account can do. Whoever can use this key on your Linux machine can do it too. And an account that may use Docker can become root on the Linux machine.

## 3. Install pc-run

```sh
git clone https://github.com/pixelGQ/pc-run.git
cd pc-run
./install.sh
```

It goes to `~/.local/libexec/pc-run`, with the command in `~/.local/bin/pc-run`; that folder has to be in your `PATH`. It needs no root.

Write the name of your PC into `~/.config/pc-run/config.json`:

```json
{
  "ssh": "my-pc"
}
```

Now `pc-run --check` should say `ok` as far as `Windows PowerShell as the shell of ssh`. All other settings have defaults, see [Reference](reference.md#configjson).

## 4. Make the virtual machine

```sh
pc-run --setup
```

It makes the folder `C:\PC-Run\run`, closed to other accounts of the PC, a small program that passes the data on, and a virtual machine that is switched off. It takes seconds. The script that does this stays in `.pc-run` of your account there. Nothing else changes: no firewall rule, no registry key, no service.

Do not make `C:\PC-Run` by hand. Windows lets every account change what is made directly below `C:\`, so `pc-run` refuses such a folder.

## 5. Build its system image

The virtual machine starts from an image with Ubuntu, Python and Node. You build it once, on the PC. That takes 5 to 15 minutes, 860 MB of download and, for a while, 45 GB of free disk; 2.4 GB stay.

Copy the folder `image` to your user folder on the PC. On Linux, in the folder `pc-run` that you cloned:

```sh
scp -r image my-pc:pc-run-image-scripts
```

On the PC, in PowerShell **as administrator**:

```powershell
cd ~\pc-run-image-scripts
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\build-image.ps1 -Folder C:\PC-Run\image
Copy-Item C:\PC-Run\image\base.vhdx C:\PC-Run\Ubuntu.vhdx
```

The script downloads Ubuntu and Node, checks both against the checksums in it, builds the image and boots it once as a test. The end has to look like this:

```
PC-RUN-IMAGE proven
ok    Ubuntu: Ubuntu 24.04.5 LTS, 7.0.0-1020-azure
...
ok    nothing failed
```

Copy the file, do not move it: a moved file keeps its old rights and is refused. More about the image: [image/README.md](../image/README.md).

## 6. Run a first job

In a project of yours, at a terminal:

```sh
pc-run --connect
```

It lists which files would go to the PC and which stay, asks what the project needs, and writes nothing before you type `yes`. What it asks in detail: [Connect a project](connect-a-project.md). Then:

```sh
pc-run -- git log -1
```

```
pc-run: the guest on the PC sleeps, starting it
...
pc-run: exit 0 | 0.1 s on the PC, 11.3 s around it | 0 MB memory
```

That is all. From now on: `pc-run -- <your command>`.

## Later

**Update.** `git pull`, `./install.sh`, then `pc-run --setup` and `pc-run --refresh`. Your settings stay. [Releases](https://github.com/pixelGQ/pc-run/releases) say when the image has to be built anew.

**Keep the PC free for a while.** `pc-run --pause 30 gaming` starts no job for 30 minutes; `pc-run --off` turns the virtual machine off at once and cuts running jobs.

## Undo

1. `pc-run --remove` deletes the virtual machine, its small program, `C:\PC-Run\run` with all packages in it, and its scripts in `.pc-run` of your account on the PC.
2. `./install.sh --undo` takes the program off the Linux machine. Your settings in `~/.config/pc-run` and the caches in `~/.cache/pc-run` stay; delete them if you want.
3. What you put on the PC yourself is left. In PowerShell as administrator: `Remove-Item -Recurse -Force C:\PC-Run, ~\pc-run-image-scripts`
4. If you set up ssh only for this, take your key out of `C:\ProgramData\ssh\administrators_authorized_keys`: whoever has it can still log in to the PC. Hyper-V and the ssh server stay as they are until you turn them off in Windows.

To take away one project only: `pc-run --forget NAME`.
