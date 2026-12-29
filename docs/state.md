# State: what has been tried, and what has not

Version 0.3, December 2026. We would rather say this here than let you find out.

[Русский](ru/state.md)

## Tried on a real PC, once

On 24 December 2026, on a PC with Windows 11 Pro, 8 cores and 32 GB, in 19 minutes from the first step to the last. We ran it ourselves; no stranger has followed the guides yet.

- installation, `--setup`, the system image (built in 3.5 minutes), a first job (11 seconds with the start of the virtual machine);
- a small npm project: `--connect`, its packages, its tests in the virtual machine;
- 41 files brought back, eight jobs side by side (with `processors` 8 and `processors_alone` [12, 2]);
- new settings while a job of 7 minutes ran, `--urgent`, `--off` under a job;
- `--forget`, `--remove`. Afterwards nothing of it was found on the PC: no virtual machine, process, service, task, firewall rule or attached disk of its own, and its folder was gone.

Every step ended as the guides say.

**Again in part with 0.2.0**, on 26 December 2026, on the same PC, in 7 minutes. Everything ended as it should:

- installation, `--setup`, the system image, first jobs with their exit codes, `--status`, `--off` and removing everything as the guide says; nothing of it was found on the PC afterwards;
- the update from 0.1.1 in the order of the [changelog](../CHANGELOG.md). Until `--refresh` the virtual machine started with the boot CD of 0.1.1 and a work disk of 12 GB, after it with one of 32 GB;
- a `.csv` in the project went to the PC with 0.1.1 and stayed here with 0.2.0;
- a job that filled its own 6 GB was told so.

**With 0.3.0**, on 28 December 2026, on the same PC, twice, 12 minutes each. Each time one step ended otherwise than we expected, and both times the order of our own trial was the reason. The first time the list for the tray was empty: we had set `tray_port` without the `--setup` that [the reference](reference.md) asks for after it. The second time a job that came two seconds after the pause still ran: pc-run learns of a pause [within about 15 seconds](tray.md). In the other run the same step ended as it should.

- installation, `--setup`, the system image, first jobs, `--status`, `--off` and removing everything; nothing of it was found on the PC afterwards;
- the update from 0.2.0 in the order of the [changelog](../CHANGELOG.md): `--setup` and a job while the virtual machine of 0.2.0 ran, a start before `--refresh`, and one after it;
- six jobs at once: three ran side by side, three waited, and the one with `--first` went before those that had come earlier. The list for the tray showed the same;
- a small npm project: `--connect` with its one yes, the packages built with the way out to agreed hosts only, a green job. Then another lock file on main, and `--renew` built the packages for it and asked nobody. A branch with the old lock file was told what to do;
- the pause from the PC. When jobs may end, the running one ended, the virtual machine went off and gave its memory back, and a job that came meanwhile ran after the pause. When it stops at once, the job ran again from its beginning after the pause.

The system image was also built whole on Windows Server 2025, on a machine of GitHub; [image/README.md](../image/README.md) has the numbers.

## Not tried yet

- **Not repeated since the run of 24 December, though the client changed:** files brought back, eight jobs side by side, new settings or `--off` while a job runs, and `--urgent`.
- **New in 0.3.0 and tried by tests only, never on a real PC in this version:** the end of one job when the guest is nearly out of memory, and `--renew` by its timer. Our own copy, from which most of this version comes, has worked at home for some days.
- **New in 0.3.2 to 0.3.4 and tried by tests only in this version:** the queue that chats share, the quick place for `--minutes 1`, and the faster start of each command. The numbers in the [changelog](../CHANGELOG.md) come from one morning's jobs, played again by both rules. Our own copy works that way at home.
- **New in 0.3.1 and tried by tests only in this version:** equal shares of the processors. The numbers in the [changelog](../CHANGELOG.md) come from a throwaway virtual machine with the same systemd. Our own copy works that way at home.
- **Tried by tests only, never on a real PC.** Of 0.1.0: which `.gitignore` of main decides about new files and about `--get`. Of 0.1.1: how long a command from the queue tries again, the repairs of its security, and which files the recipes take; those of npm and pnpm have built packages with a real Docker. Of 0.2.0: what a command hears when the work disk of 32 GB that all jobs share is full, the smaller one of 12 GB when under 100 GB are free on the PC, and all names that stay except the `.csv` above, with the dumps of SQL, freeing such a file with `"send"`, and capital letters in `"keep"`.
- The default settings: the run used 8 processors, the default is 4.
- A second PC, Windows 10, a PC where something of Windows is missing, days of use.
- Somebody who follows the guides without knowing the program.
- The recipes for pnpm, pip and uv on the PC. They built the packages of small sample projects, and those ran without a network in a container. No recipe has met a big project.
- A layer build that reaches one of its limits with a real Docker: its clock, the 16 MB of its log, its size.
- The door with Docker without root, with SELinux (Fedora, RHEL), with `build_local` or `build_proxy`. Where it cannot work, a build should stop and say so.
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
- A `pc-run` that is stopped (Ctrl-Z) or loses its line while it sends its files keeps the virtual machine on for 5 minutes; then its job is given up.
- `pc-run` does not register its Hyper-V socket service in the PC's registry. Connections from the host to a Linux guest worked without it (measured on Windows 11).

