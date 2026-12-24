# pc-run

`pc-run -- npm test` runs that command of your git worktree on your own Windows PC instead of your Linux machine. The worktree goes as it is: commit, uncommitted changes, new source files; any other new file goes once git knows it. The command runs in a small Linux guest under Hyper-V that has no network. Its output streams back and `pc-run` exits with its exit code. It is for developers, and their coding agents, whose Linux machine is too small or too busy for their test jobs.

**State: early.** It has run whole on one real PC, once. Read [Limits](#limits-and-what-is-not-proven) first.

## In short

| | |
| --- | --- |
| **For whom** | You work on a Linux machine and also own a Windows PC (x86-64) that is often idle. Not for tests that need the internet, Windows, Docker or a graphics card, and not for a team |
| **What it needs** | On the PC: Hyper-V (not in Windows Home), an OpenSSH server, 9 GB of free memory, 80 GB of free disk. On the Linux machine: Python, git, ssh; Docker only for projects with packages. The [whole list](#what-you-need) |
| **What it does to the PC** | One virtual machine without a network, one folder, and one small program that runs while the virtual machine does and up to ten minutes longer. While tests run the virtual machine takes 5 to 8 GB of memory; it turns itself off after 4 idle minutes. `pc-run` changes no firewall rule, registry key or Defender setting, installs no service, and nothing of it starts with Windows |
| **First result** | Plan half an hour once ssh to the PC works, most of it one download and the build of the base image. On the one PC where we tried it, by people who know it, the build took 3.5 minutes, and the first job, with the start of the virtual machine, 11 seconds. If Hyper-V is missing, that comes first and needs a restart |
| **My project** | `pc-run --connect` in the project: it shows what would go to the PC, and asks. [Guide](docs/connect-a-project.md) |
| **Get rid of it** | `pc-run --remove`, `./install.sh --undo`, then delete the image: [Undo](#undo) |

## The path of a job

```
Linux machine                Windows PC                  guest VM (Hyper-V, offline)
-------------                ----------                  ---------------------------
worktree
  | snapshot as git objects,
  | secrets left out
  +------- ssh ------------> relay on 127.0.0.1 ------->  agent (Hyper-V socket)
                             host.ps1 starts the VM         | one sandbox per job
                                                            v
terminal <---------------- output, exit code, asked-for files
```

The guest boots from a throwaway disk over a read-only base image and turns itself off after 4 idle minutes, or after half a minute when the next start would give it clearly more or less memory. It is not a copy of your machine. The command starts in the same folder of the repository, but under `/home/runner/project` (`/home/runner/work` with a base), with the tools of the guest. In the job's repository `main` and `origin/main` are the merge base, and HEAD is one commit on top of it. Commit ids and older history differ from yours.

## What you need

**Linux machine:** Python 3.9 or later at `/usr/bin/python3`, git 2.31 or later, the OpenSSH client (`ssh`, `scp`) and `libarchive.so.13`. For [layers](#packages-layers) also Docker and `mksquashfs` 4.5 or later.

**Windows PC:**

- Windows with Hyper-V, and Windows PowerShell 5.1.
- OpenSSH Server, with Windows PowerShell as its [default shell](https://learn.microsoft.com/windows-server/administration/openssh/openssh-server-configuration). With `cmd.exe` nothing works. A PowerShell profile of that account must not read input or print.
- An account that may manage Hyper-V.
- The [base image](image/README.md) as a `.vhdx` file. You build it yourself with the script in `image/`, see step 3 below; that needs 45 GB of free disk for a while. Without an image no job runs.
- With the default settings: 9 GB of free memory and 80 GB of free disk when the guest starts. Of what Windows can still promise to programs (its commit limit: memory and page file) 9 GB must be left too; what programs have reserved counts there, also when they do not use it.
- Folders that no other account of the PC may change, see step 2 below.

**Between them:** an alias in `~/.ssh/config` that logs in with a key and no prompt, to a host key that is already known. `pc-run` never asks and never accepts a new host key.

`pc-run` can do on the PC whatever that account can do. If the account is an administrator, everyone who can use the key on the Linux machine is one too. And an account that may use Docker on the Linux machine, as layers need it, can become root there.

## Install, first job, undo

```sh
./install.sh   # program in ~/.local/libexec/pc-run, link ~/.local/bin/pc-run
```

**`pc-run --check` says at any time which step comes next**, in plain words and with its command.

`install.sh` writes `config.json` and `environments.json` to `~/.config/pc-run/` when they are missing, and never changes existing ones. Have `~/.local/bin` in your `PATH`. Then:

1. In `config.json`, set `"ssh"` to your alias.
2. `pc-run --setup`, once: creates the folder (closed to other accounts of the PC, as are missing folders above it), the relay and the virtual machine.
3. Build the base image. Copy the folder `image/` to your user folder on the PC and run there, in PowerShell as administrator:

   ```powershell
   powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\build-image.ps1 -Folder D:\pc-run-image
   Copy-Item D:\pc-run-image\base.vhdx C:\PC-Run\Ubuntu.vhdx
   ```

   The first line downloads Ubuntu and Node and needs 45 GB of free disk, see [image/README.md](image/README.md). The target is the path in `image`. Copy the file, do not move it there: a moved file keeps its old rights.
4. In a worktree of your project, at a terminal: `pc-run --connect`. It lists what of the project would go to the PC and what stays, and asks before it writes anything. At its end it builds the guest's boot CD (`--refresh`).
5. There too: `pc-run -- python3 -c 'print(1)'`

What `--connect` asks, packages from npm or pip, and how to write the entry by hand: [Connect a project](docs/connect-a-project.md).

`--setup` and every start of the guest refuse a `folder` or `image` that another account of the PC owns or may change, and folders on the way that it may rename. Windows lets every account change what is made directly below `C:\`, so let `--setup` make the folder; one that you made by hand is refused.

Run `--refresh` again after you change either file or update `pc-run`; only `repositories`, `keep`, `send` and `trust_main` count at once without it, for all that is sent from then on. What was sent before stays as it is: after a stricter `keep` or `send`, `pc-run --layer NAME` makes a new layer, and `--refresh` a new boot CD for the environment with `base`. `pc-run` names both when they are needed. Run `--setup` again after an update of `pc-run`, and after you change `neighbours` or a setting for memory: the relay knows them too, and a new one comes at the next start of the guest. Before you change `vm` or `folder`, run `pc-run --remove`; set up again afterwards.

After a `--refresh` the running guest goes on and takes every command whose environment did not change. It restarts when it is through. When all running jobs are known to end within 2 minutes, only urgent commands and those that took under a minute last time start beside them, for at most 3 minutes; if it is not through by then, everything goes on and it tries again 5 minutes later. A command that needs the renewed guest waits up to 25 minutes. Once it has waited 10, the old guest makes room also when nobody knows how long its jobs take, unless one is known to need more than 3 minutes. A change of `agent.py` or `launch.sh` counts for every environment.

### Undo

1. `pc-run --remove`: deletes the virtual machine, its small program and `folder`, with the layers in it.
2. `./install.sh --undo`: takes the program off the Linux machine. Your files in `~/.config/pc-run` and the caches in `~/.cache/pc-run` stay; delete them if you want.
3. On the PC, what you put there yourself is left: the base image, the folder it was built in, and your copy of `image/`. The image is read-only, so with the paths from above, in PowerShell as administrator: `Remove-Item -Recurse -Force C:\PC-Run, D:\pc-run-image`

To take away one project only: `pc-run --forget NAME`.

## Daily use

```sh
pc-run -- npm test
pc-run "cd apps/web && npx vitest run test/menu.test.ts"   # one argument is a shell command
pc-run --pictures /tmp/shots -- node test/pictures.mjs
pc-run --get dist -- npm run build
```

Options come before the command; `pc-run --help` prints a short manual.

**New files.** One that git does not know goes by itself only when its name is that of source code: `.js`, `.ts` and their relatives, `.py`, `.rs`, `.go`, `.sh`, `.sql`, `.css`, `.html`, `.md`. Any other (`.txt`, `.json`, `.java`, a picture, a file without an ending) stays, because only you know what is in it. `git add -N <file>` makes git know it without staging its content. New source in a folder for secrets (`secrets`, `.ssh`) waits for that too. A new file that main ignores (its `.gitignore` files as they are, or where your branch left it) stays as well when the branch does not ignore it. New files that go and what stayed are named before the job, and what git does not know again at its end: the first eight, or all with `--verbose`.

**Pipes.** The command runs in bash with `pipefail`: `npm test | tail` fails when the test fails. `| head` on a long output therefore ends with 141, because `head` closes the pipe early; put `set +o pipefail;` in front when that is fine.

| Option | Meaning |
| --- | --- |
| `--pictures DIR` | save the files the command wrote to `$PC_RUN_RESULTS`, also when it failed. `DIR` is new, empty, or was filled by `pc-run` before |
| `--get PATH` | bring a file or folder back to the same place; repeat for more. Nothing changes unless the command passed and all of it arrived. No links, `.git`, `node_modules` or files called `HEAD`. It ends with 76 and changes nothing when one of the files would replace one that the job did not get (it stayed here, is ignored, unknown to git, or of a submodule or another repository inside), has a name that stays here, or changed here since the job was sent; `pc-run` names it. Ignored files are replaced only when git ignores PATH itself, as `dist` with the line `dist/`; `dist/*` ignores only what is in it. That line has to be on main, today and where your branch left it, or in your own ignore list |
| `--env NAME=TEXT` | set a variable for the command |
| `--minutes N` | stop the command after N minutes (default 15, at most 60) |
| `--wait N` | try again for N minutes when the PC is off or full (default: 10 when it is full, 25 for a renewed guest, else 0). It does not wait for a step that is missing, such as `--refresh`. After a job was cut the time starts anew, five times at most |
| `--urgent WHY` | start next, before all who wait. Only to repair a fault that people have right now; everybody in the queue reads WHY (at most 80 characters). One per clone, its worktrees included; a second one queues as usual. Between two urgent ones goes one job that has waited over 10 minutes. Running jobs are not cut. Needs `--` before the command |
| `--here` | run on the Linux machine instead, with the time limit; no pictures |
| `--old-deps` | run although the worktree changes the files the guest's packages are made from |
| `--verbose` | name all files that stayed, not only the first eight, and print the times of each step |
| `--look [--from COMMIT]` | list what of this repository would go to the PC, what stays and why, and what its layer holds; tables, databases, dumps and big files stand apart. Also for a repository that is not approved. Sends nothing, starts nothing on the PC, writes nothing. `--verbose` names every file; `--from`: the commit for the layer |
| `--connect [NAME]` | let this repository go to the PC. Shows the lists of `--look`, asks what has to stay and what packages it needs, shows the entry for `environments.json` and the recipe, and writes only after `yes` typed at a terminal; the file from before stays beside it. Building the packages and sending them is a second question. Without a terminal it prints and writes nothing. `NAME`: the environment, else after the repository |
| `--forget NAME` | take a project away again: its entry, its layer and what a build left here, its layers on the PC. Shows all of it first and removes it only after `yes` typed at a terminal. Your own recipe and the base image stay. With `owner/name` instead it takes only that repository out of the entries that name it. Needs the PC; exit 1 when the running guest still uses a layer, then again later |
| `--check` | name the first thing that is still missing for a job, and the command that mends it: programs, ssh, the shell on the PC, Hyper-V, the image, an approved repository, the packages, `--refresh`. It logs in to the PC but starts and changes nothing. Exit 0 when nothing is missing, else 1 |
| `--status` | what runs and waits on the PC |
| `--pause N [--at HH:MM] REASON` | start no jobs for N minutes (1 to 60); waiting jobs keep their place, running ones finish. Only for this account on this machine |
| `--resume` | end the pause |
| `--off` | turn the guest off now; this cuts running jobs |
| `--setup`, `--refresh`, `--remove` | see above |
| `--layer NAME [--from COMMIT]` | build a project's packages (default commit: `origin/main`, else `origin/master` or `origin/HEAD`) |
| `--belongs -- CMD` | run nothing; exit 0 if CMD is a build or test in a worktree whose packages are on the PC (`base` or a built layer), else 1 (for your own scripts) |

| Exit code | Meaning |
| --- | --- |
| the command's own | it ran; the last line on stderr starts with `pc-run: exit N` |
| 75 | no result from the PC (off, full, not set up, or a fault of `pc-run`); the reason is printed, and the advice to try again only when the PC is off or full |
| 76 | the command passed, but not all of its files came back |
| 78 | refused: repository not approved, a wrong value in the configuration or `.pc-run.json`, other dependencies, a token in the command, a variable or a path |
| 124 | out of time |
| 137 | a process was killed, usually for memory |
| 141 | the reader of a pipe left early, see above; also when the output of `pc-run` itself is closed |
| 2, 130, 143 | no arguments; Ctrl-C; terminated |

A job sees `PC_RUN=1`. Up to 8 jobs run side by side when processors and memory allow (with the default 4 processors at most four short ones, or two long ones and a short one); the others wait in a queue of at most 40. If the guest goes away, the job is sent again, up to three tries, so a command can start more than once. One that has ended does not run again: if the connection breaks while its files are on their way, you get its exit code, or 76 when it passed and you asked for files.

## Connecting a project

**[Connect a project](docs/connect-a-project.md)** is the guide: what travels and how to see it before, complete examples for npm, pnpm, Python and a project without packages, the second project, how to disconnect, the first errors.

In short: `pc-run --connect` in the project shows what would go and asks. A repository can use `pc-run` only when an environment in `~/.config/pc-run/environments.json` names it by its origin. Everything else is refused before anything is sent. A file in the repository cannot approve itself. Approving means: you have checked which of its files may go to the PC.

An environment name starts with a small letter and has at most 31 small letters, digits and dashes. A project may add `.pc-run.json` in its root, all keys optional: `environment` (when several are approved), `prepare` (a command before each job, at most 10 minutes, instead of the environment's), `env` (variables).

### Packages: layers

The guest is offline, so a job cannot install anything. A layer is one read-only disk with a project's packages and its main branch. `pc-run --layer NAME` makes it, and the next `pc-run --refresh` brings it into use. How it is made says a recipe: `"recipe"` in the entry names one that comes with `pc-run` (`npm`, `pnpm`, `pip`, `uv`), and without that key it is your own file `~/.config/pc-run/layers/NAME.sh`. A file of yours with the name of one of ours goes before it.

The recipe runs in a throwaway Docker container on the Linux machine. It gets no folder of that machine, no secret and no Docker socket, but it does have the network of that machine: the internet, your local network, services of the Linux machine itself, its VPN, and in a cloud the address 169.254.169.254 with the machine's keys. [Rules for the firewall](docs/connect-a-project.md#the-network-of-the-container), not tried by us, are meant to close all but the internet. Docker adds the proxy settings of `~/.docker/config.json`, which can hold a password. The container has a network of its own, 60 minutes and 16 GB. **Code of the packages may run in it.** The shared part (`layers/common.sh`) turns off install scripts and npm packages from git, and the recipe `pnpm` ignores pnpmfiles that the entry does not name, but a package manager may have other ways. `pip` takes only packages with a hash; its `wheels` installs a list of `NAME==VERSION --hash=sha256:...` and refuses anything else in it. `fetch_node` wants the sha256 of the Node archive. A job whose `inputs` differ from the layer's is refused; of a `package-lock.json` the project's own version number does not count. A `package.json` counts as a whole, so name it in `reads` and only the lock file in `inputs`.

The other way is one environment with `"base": true`: the guest checks out its main once per boot and runs `prepare` there, with packages that are already in the base image. Run `--refresh` for it inside a clone of that repository.

## Configuration

Every value is checked before use; a wrong one or an unknown key is named.

| File and key | Default | Meaning |
| --- | --- | --- |
| **config.json** `ssh` | required | ssh alias of the PC |
| `vm` | `PC-Run` | name of the virtual machine |
| `folder` | `C:/PC-Run/run` | Windows folder of `pc-run`, no spaces; `--remove` deletes it |
| `image` | `C:/PC-Run/Ubuntu.vhdx` | base image, outside `folder` |
| `account`, `home` | `runner`, `/home/runner` | guest account for jobs; must match the image |
| `instance_id` | `pc-run` | cloud-init instance id of the boot CD |
| `processors` | `4` | virtual processors of the guest |
| `memory_gb` | `5` | the least memory of the guest; with less it does not start |
| `memory_most_gb` | `8`, or `memory_gb` when that is more | the most memory of the guest. Each start takes, in whole GB, what is free less `memory_free_gb`, or less the largest `memory_gb` of the `neighbours` when that is more |
| `memory_free_gb` | `4` | memory that stays free on the PC when the guest starts |
| `commit_free_gb` | `4` | the same for what Windows can still promise to programs (its commit limit). Less lets a guest start on a PC whose programs reserve much; the programs then get less. A neighbour's memory is always kept free in both |
| `disk_free_gb` | `80` | free disk needed to start the guest |
| `processors_alone` | `[4, 2]` | `[a, b]`: jobs get what keeps at most `a` processors of the PC in use, but at least `b`; when no neighbour runs. `b` not above `processors`; jobs never count more than that |
| `processors_beside` | `[3, 1]` | the same while one of the `neighbours` runs; without neighbours it never applies. Other VMs only count with the processors they use |
| `relay_port`, `guest_port` | `47501`, `5001` | loopback port on the PC, socket port of the guest |
| `layer_folder` | `~/.cache/pc-run/layers` | where layers are built |
| `here` | `[]` | words put before a `--here` command, such as your own job queue |
| `heavy` | `[]` | more programs or script paths that `--belongs` counts as heavy |
| `neighbours` | `[]` | up to 8 other VMs that go first: `{"vm"}`, or with `folder`, `files`, `memory_gb`: a new file there announces a start that wants that memory, and the guest makes room |
| **environments.json** `repositories` | `[]` | list of `owner/name` (GitHub) or `host/owner/name` that may use this environment |
| `trust_main` | `false` | `true`: read for secrets only what differs from main |
| `keep` | `[]` | file patterns that never go to the PC |
| `send` | `[]` | file patterns that may go although the name looks secret; an exact path also passes the content check |
| `env` | `{}` | variables for every job |
| `prepare` | `""` | command before each job |
| `pictures` | `""` | command before the job's command when `--pictures` is used |
| `start` | `""` | command that starts what a job needs beside it, such as a database |
| `layer.recipe` | the environment's name | how the packages are put together: `npm`, `pnpm`, `pip` and `uv` come with `pc-run`; any other name is a file of yours, `~/.config/pc-run/layers/<name>.sh` |
| `layer.inputs` | required in `layer` | files a layer is made from |
| `layer.reads` | `[]` | more files the recipe reads; a change does not outdate the layer |
| `layer.mounts` | `[]` | folders below `/opt` or `/usr` that the layer provides |
| `base` | `false` | the one environment with a prepared checkout; not together with `layer` |
| `dependencies.paths` | `[]` (everywhere) | base only, like all `dependencies`: where to look for files that decide about packages |
| `dependencies.names` | `package.json`, lock files of npm, pnpm and yarn, `pnpm-workspace.yaml`, `.nvmrc`, `.pnpmfile.cjs`, `.npmrc` | their file names |
| `dependencies.folders` | `["patches/"]` | folders that count as a whole |
| `dependencies.pin` | `""` (no check) | local file with the dependency hash of the image (`--refresh` prints the hash on a mismatch) |
| `dependencies.ignore` | `{}` | top-level keys of a JSON file that decide no package, by file name: `{"package.json": ["exports"]}` |
| `generators_ignore` | `[]` | base only: if only such files changed, `prepare` is not run again |

The variable `PC_RUN_LAYER_MEMORY` (default `700m`) limits the memory of a layer build.

## Threats and defences

A job may run code written by an agent or by a package, so treat it as hostile.

| A job could try to | What stops it |
| --- | --- |
| reach the PC, your network or the Linux machine | The VM has no network card, no serial pipe and only its own disks; checked at each start of the guest. A job also has its own empty network namespace. The Hyper-V socket to the PC is closed to it, and so are 32-bit system calls and `io_uring` |
| change the tools, or what the next job sees | Image, prepared checkout and layers are read-only; each job writes to its own copy, deleted afterwards. Own process, IPC and mount namespaces, no capabilities, no new privileges |
| read another project's files or commands | Each project has its own object store and sees only its environment's layer. The commands and variables of other jobs are hidden, each job has its own terminals, `/run` is read-only and the kernel's keyring is closed. Worktrees of one project share a store |
| become root in the guest | No program of root starts when a job crashes, and the sockets of root's services are closed. The guest is offline and is wiped at the next start. But such a job can read and change every job of that boot, results included. Between it and the PC is Hyper-V |
| use up the PC | Fixed number of processors (lowest weight), memory within the limits you set, a 12 GB work disk. Per job: 2300 MB of memory, 3000 processes, 6 GB of disk, the time limit. Two jobs that fill their 6 GB together fill the work disk, and then the other jobs of that moment fail too |
| take your secrets | Ignored new files never go, also when a branch changes `.gitignore`: what main ignores, today or where the branch left it, and what your own ignore list names, stays until you make git know the file (`git add -N`). A file with a git filter (git-crypt, LFS) that is not set up in the repository's own configuration stays, once it differs from the index. Names such as `.env*`, keys and credential files stay, committed or not, and so does a copy of one under any other name. File contents are searched for private keys and tokens, also in UTF-16, and so are the names of files and folders. New files that are no source stay until git knows them. Three states of the project are sent: your files as they are, your last commit, and the merge base with main. So a file that your branch deleted still goes, because main had it. No other commit is sent with a job; `--layer` sends all files of `origin/main` or of the commit after `--from`, and `--refresh` those of `origin/main` for an environment with `base`, by the same rules, and both say so. [SECURITY.md](SECURITY.md) has the exact rules and their gaps |
| attack the Linux machine with its results | Only plain files under requested names, never executable, never `.git` or `HEAD` (no hidden repository), links not followed. Nothing of `--get` replaces a file that the job did not get, or that changed here meanwhile; only below a path that git ignores itself, on main too, such as `dist`, are ignored files replaced, but none whose name looks secret. At most 2000 files and 128 MB |
| attack your terminal with its output | Control characters and signs that turn the direction of text become a `?`, also in the messages of `pc-run`. Colours stay on a terminal. In a job's output the carriage return stays, for progress lines: a job can overwrite its own last line. Output is cut at 32 MB, and the Linux side checks that |
| fake the result of another job | Each job has its own connection, and the agent reports its exit code (not safe against root in the guest, see above) |

Know these too:

- Every program on the PC can reach the relay's loopback port (`relay_port`), or take it while the relay is not running. Both ends therefore prove that they have the key, without sending it, before anything is sent or believed. Without the key a program learns the version of the guest and can keep `pc-run` from getting through, nothing else.
- Programs that run under your own account on the PC, or as administrator, can read the key.
- Members of the group Hyper-V Administrators can stop, change and look into every virtual machine of the PC. Who may write into the `folder` of one of the `neighbours` can keep the guest off with new files there.
- A job decides its own exit code and output. What `--get` brings back was written by the job: look at it before you run it.
- The secret search knows common patterns only. It can miss a secret, see [SECURITY.md](SECURITY.md).
- The approval by origin protects against mistakes, not against a program on your Linux machine that changes the origin.

## Limits and what is not proven

- **It has run on one real PC, once** (Windows 11 Pro, 8 cores, 32 GB, 24 December 2026, 19 minutes from the first step to the last): install, `--setup`, the base image, jobs, a small npm project with `--connect` and its tests in the guest, 41 files back, eight jobs side by side (with `processors` 8 and `processors_alone` [12, 2]), a renewal while a job of 7 minutes ran, `--urgent`, `--off` under a job, `--forget`, `--remove`. Every step ended as this page says, and afterwards nothing of it was found on the PC: no virtual machine, process, service, task, firewall rule or attached disk of its own, and its folder was gone. Not yet: the default settings, a second PC, a stranger who follows this page, a PC where something of Windows is missing, a `base`, `neighbours`, days of use. The tests that come with it run without a PC.
- After that run the client was changed in one place: which `.gitignore` of main decides about new files and about `--get`. Its tests cover that, the PC has not seen it.
- The base image was built whole twice, on that PC and on Windows Server 2025 on a machine of GitHub; [image/README.md](image/README.md) has the numbers.
- A layer was built with real Docker and used in the guest once, by npm, 15 MB. **Not tried with a real Docker:** what happens when a layer build reaches one of its limits (its clock, the 16 MB of its log, its size), and the [rules for the firewall](docs/connect-a-project.md#the-network-of-the-container). The tests of `layer.py` put stand-ins in the place of Docker.
- **No person has reviewed its security**, only AI agents, layers included. The recipes for pnpm, pip and uv built the packages of small sample projects with the real programs before their last changes, and those ran without a network in a container; not yet in the guest. No recipe has met a big project.
- A `pc-run` that is stopped (Ctrl-Z) or loses its line while it sends its files keeps the virtual machine on, with its memory, until it goes on or its connection ends; `--status` shows no job then. End that `pc-run`, or use `pc-run --off`, which cuts all jobs.
- `pc-run` does not register its Hyper-V socket service in the PC's registry. Connections from the host to a Linux guest worked without it (measured on Windows 11).
- The guest runs Linux x86-64 only, so no Windows or macOS tests.
- Written for one Linux machine and one PC.
- An untracked file over 20 MB is not sent. A snapshot may add at most 256 MB to what the guest has, a layer is at most 4 GB, and the packed main of a `base` must be under 128 MB.
- Files that stay here are missing in the guest. A test suite without them can pass. `pc-run` prints how many stayed.

## Planned

To show the jobs of `pc-run` in the tray of the PC. Not yet: until then `pc-run --status` on the Linux machine, see [Watch it](docs/connect-a-project.md#watch-it).

## Tests

`python3 -IB test_pc_run.py`, `python3 -IB test_seed_iso.py` (needs libarchive) and `python3 -IB image/test_image.py` (its PowerShell part needs `pwsh`). `powershell -File test_host.ps1` tests on Windows who may write into the folder, how much memory the guest gets, and in which order `--check` finds what is missing. None of them needs Hyper-V, and none covers the start of the guest, its memory on a real PC, or the relay at work: of `relay.cs` only the wording is tested, and on GitHub that it compiles. Those were seen only in the [run on a real PC](#limits-and-what-is-not-proven).

## Release

`release.py` copies the files of one commit into a new repository with a single commit and no remote, and makes nothing when it finds a name from your list, a key or a token. `./release.py` without arguments prints how to call it. The history of a working copy is not for publishing.

## Licence

[MIT](LICENSE).
