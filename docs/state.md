# State: what has been tried, and what has not

Version 0.1, December 2026. We would rather say this here than let you find out.

[Русский](ru/state.md)

## Tried on a real PC, once

On 24 December 2026, on a PC with Windows 11 Pro, 8 cores and 32 GB, in 19 minutes from the first step to the last. We ran it ourselves; no stranger has followed the guides yet.

- installation, `--setup`, the system image (built in 3.5 minutes), a first job (11 seconds with the start of the virtual machine);
- a small npm project: `--connect`, its packages, its tests in the virtual machine;
- 41 files brought back, eight jobs side by side (with `processors` 8 and `processors_alone` [12, 2]);
- new settings while a job of 7 minutes ran, `--urgent`, `--off` under a job;
- `--forget`, `--remove`. Afterwards nothing of it was found on the PC: no virtual machine, process, service, task, firewall rule or attached disk of its own, and its folder was gone.

Every step ended as the guides say.

The system image was also built whole on Windows Server 2025, on a machine of GitHub; [image/README.md](../image/README.md) has the numbers.

## Not tried yet

- **The client changed after that run.** 0.1.1 went through its first and last part again on 25 December: installation, `--setup`, the system image, first jobs with their exit codes, `--status`, `--off` and removing everything. Not repeated on a real PC: a project with packages, files brought back, eight jobs side by side, a renewal under a job and `--urgent`. New in 0.1.0 and tried by tests only: which `.gitignore` of main decides about new files and about `--get`. New in 0.1.1 and tried by tests only: how long a command from the queue tries again, the repairs of its security, and which files the recipes take; those of npm and pnpm have built packages with a real Docker.
- The default settings: the run used 8 processors, the default is 4.
- A second PC, Windows 10, a PC where something of Windows is missing, days of use.
- Somebody who follows the guides without knowing the program.
- The recipes for pnpm, pip and uv on the PC. They built the packages of small sample projects, and those ran without a network in a container. No recipe has met a big project.
- A layer build that reaches one of its limits with a real Docker: its clock, the 16 MB of its log, its size.
- The [firewall rules](connect-a-project.md#the-network-while-packages-are-built) for that build.
- An environment with `base`, and `neighbours`.
- The [example for GitHub Actions](in-your-checks.md#github-actions) with a runner.

## Security

**No person has reviewed it**, only AI agents. What they found is repaired or stands under [Known gaps](../SECURITY.md#known-gaps).

## Limits

- The jobs run on Linux x86-64 (Ubuntu 24.04). There are no tests for Windows or macOS.
- It is written for one Linux machine and one PC.
- One job: 2300 MB of memory, 6 GB of disk, 3000 processes, 60 minutes at most.
- A new file over 20 MB is not sent. A job may add at most 256 MB to what the PC has, a layer is at most 4 GB, and the packed main of a `base` must be under 128 MB.
- Files that stay on Linux are missing on the PC. A test suite without them can pass. `pc-run` prints how many stayed.
- A `pc-run` that is stopped (Ctrl-Z) or loses its line while it sends its files keeps the virtual machine on, with its memory, until it goes on or its connection ends; `--status` shows no job then. End that `pc-run`, or use `pc-run --off`, which cuts all jobs.
- `pc-run` does not register its Hyper-V socket service in the PC's registry. Connections from the host to a Linux guest worked without it (measured on Windows 11).

## Planned

- The jobs in the tray of the PC, with a button that frees it. Until then: `pc-run --status` and `pc-run --pause` on Linux.
