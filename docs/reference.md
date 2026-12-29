# Reference

All options, exit codes and settings. To begin with, [Install](install.md) and [Connect a project](connect-a-project.md) are easier to read. "The guest" is the virtual machine on the PC.

[Русский](ru/reference.md)

- [Commands](#commands), [options](#options), [exit codes](#exit-codes)
- [What a job meets](#what-a-job-meets)
- [config.json](#configjson), [environments.json](#environmentsjson), [.pc-run.json](#pc-runjson)
- [Layers](#layers)
- [When the guest renews itself](#when-the-guest-renews-itself)
- [Which folders are refused](#which-folders-are-refused)

## Commands

```sh
pc-run -- npm test
pc-run "cd apps/web && npx vitest run test/menu.test.ts"   # one argument is a shell command
pc-run --pictures /tmp/shots -- node test/pictures.mjs
pc-run --get dist -- npm run build
```

Options come before the command; `pc-run --help` prints a short manual.

**New files.** One that git does not know goes by itself only when its name is that of source code: `.js`, `.ts` and their relatives, `.py`, `.rs`, `.go`, `.sh`, `.sql`, `.css`, `.html`, `.md`. Any other (`.txt`, `.json`, `.java`, a picture, a file without an ending) stays, because only you know what is in it. `git add -N <file>` makes git know it without staging its content. New source in a folder for secrets (`secrets`, `.ssh`) waits for that too. A new file that main ignores (its `.gitignore` files as they are, or where your branch left it) stays as well when the branch does not ignore it. New files that go and what stayed are named before the job, and what git does not know again at its end: the first eight, or all with `--verbose`.

**Pipes.** The command runs in bash with `pipefail`: `npm test | tail` fails when the test fails. `| head` on a long output therefore ends with 141, because `head` closes the pipe early; put `set +o pipefail;` in front when that is fine.

## Options

| Option | Meaning |
| --- | --- |
| `--pictures DIR` | save the files the command wrote to `$PC_RUN_RESULTS`, also when it failed. `DIR` is new, empty, or was filled by `pc-run` before |
| `--get PATH` | bring a file or folder back to the same place; repeat for more. Nothing changes unless the command passed and all of it arrived. No links, `.git`, `node_modules` or files called `HEAD`. It ends with 76 and changes nothing when one of the files would replace one that the job did not get (it stayed here, is ignored, unknown to git, or of a submodule or another repository inside), has a name that stays here, or changed here since the job was sent; `pc-run` names it. Ignored files are replaced only when git ignores PATH itself, as `dist` with the line `dist/`; `dist/*` ignores only what is in it. That line has to be on main, today and where your branch left it, or in your own ignore list |
| `--env NAME=TEXT` | set a variable for the command |
| `--minutes N` | stop the command after N minutes (default 15, at most 60). With 1 it counts as a short command from the first time on, and those hardly wait: [the queue](#the-queue) |
| `--wait N` | try again for N minutes when the PC is off or full (default: 10 when it is full, 25 for a renewed guest, 20 once the command had a place in the queue, else 0). It does not wait for a step that is missing, such as `--refresh`. The N minutes begin anew each time the command gets a place in the queue, and when its job was cut, the latter five times at most |
| `--urgent WHY` | start next, before all who wait. Only to repair a fault that people have right now; everybody in the queue reads WHY (at most 80 characters). One per clone, its worktrees included; a second one queues as usual. It does not wait for a free processor, only for memory and a place. Running jobs are not cut. Needs `--` before the command |
| `--first WHY` | start after the urgent ones and before all others: the check that a merge or a release waits for. WHY and the `--` as with `--urgent`. Two per chat; a third one queues as usual |
| `--here` | run on the Linux machine instead, with the time limit; no pictures |
| `--old-deps` | run although the worktree changes the files the guest's packages are made from |
| `--verbose` | name all files that stayed, not only the first eight, and print the times of each step |
| `--look [--from COMMIT]` | list what of this repository would go to the PC, what stays and why, and what its layer holds; tables, databases, dumps and big files stand apart. Also for a repository that is not approved. Sends nothing, starts nothing on the PC, writes nothing. `--verbose` names every file; `--from`: the commit for the layer |
| `--connect [NAME]` | let this repository go to the PC. Shows the lists of `--look`, asks what has to stay and what packages it needs, shows the entry for `environments.json` and from where its packages come, and writes only after `yes` typed at a terminal; the file from before stays beside it. The same yes builds the packages and sends them. Without a terminal it prints and writes nothing. `NAME`: the environment, else after the repository |
| `--forget NAME` | take a project away again: its entry, its layer and what a build left here, its layers on the PC. Shows all of it first and removes it only after `yes` typed at a terminal. Your own recipe and the system image stay. With `owner/name` instead it takes only that repository out of the entries that name it. Needs the PC; exit 1 when the running guest still uses a layer, then again later |
| `--check` | name the first thing that is still missing for a job, and the command that mends it: programs, ssh, the shell on the PC, Hyper-V, the image, an approved repository, the packages, `--refresh`. It logs in to the PC and brings its script there, into `.pc-run` of your account, but starts and changes nothing else. Exit 0 when nothing is missing, else 1 |
| `--status` | what runs and waits on the PC, and what the next job waits for; when the virtual machine is off, why it did not start in the last two minutes |
| `--pause N [--at HH:MM] REASON` | start no jobs for N minutes (1 to 60); waiting jobs keep their place, running ones finish. Only for this account on this machine. The owner of the PC can pause it too, for everybody: [See your jobs in the tray](tray.md) |
| `--resume` | end the pause |
| `--off` | turn the guest off now; this cuts running jobs |
| `--setup` | make the folder, the relay and the virtual machine on the PC; also after an update of `pc-run` |
| `--refresh` | tell the virtual machine about changed settings and new layers |
| `--remove` | delete the virtual machine, the relay, `folder` with all layers, and the scripts in `.pc-run` of your account there |
| `--layer NAME [--from COMMIT]` | build a project's packages (default commit: `origin/main`, else `origin/master` or `origin/HEAD`). It asks when no yes covers them: [the yes to packages](#the-yes-to-packages) |
| `--renew` | one round for a timer: build the packages anew of each project whose lock file changed on main, then `--refresh`. Never asks: [Renewal by itself](connect-a-project.md#renewal-by-itself) |
| `--belongs -- CMD` | run nothing; exit 0 if CMD is a build or test in a worktree whose packages are on the PC (`base` or a built layer), else 1 (for your own scripts) |

## Exit codes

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

## What a job meets

A job sees `PC_RUN=1`. Up to 8 jobs run side by side when processors and memory allow; the others wait in [the queue](#the-queue). If the guest goes away, the job is sent again, up to three tries in a row, so a command can start more than once; the line `pc-run: the output above does not count, its run was cut off` in the output then separates the runs. With `--wait` it goes on after that. One that has ended does not run again: if the connection breaks while its files are on their way, you get its exit code, or 76 when it passed and you asked for files.

The guest boots from a throwaway disk over a read-only system image and turns itself off after 4 idle minutes, or after half a minute when the next start would give it clearly more or less memory. It is not a copy of your machine. The command starts in the same folder of the repository, but under `/home/runner/project` (`/home/runner/work` with a base), with the tools of the guest. In the job's repository `main` and `origin/main` are the merge base, and HEAD is one commit on top of it. Commit ids and older history differ from yours.

`PC_RUN_CPU_PRESSURE` names a file of the Linux kernel (`cpu.pressure`) that says how long the job stood still for want of a processor. A test that measures time can read it and wait longer instead of failing. The last line of `pc-run` says `processors short for 12 s` when it was 5 seconds or more; `pc-run` remembers the time without them.

### The queue

It holds 40 jobs at most. Who is next:

1. `--urgent`, then `--first`.
2. Then projects take turns: next is the one that used least of the PC in the last hour, within it the chat that did, then the oldest job.
3. A job that has waited over 10 minutes, or through a [pause](tray.md), gets every second start, so nobody waits for ever.
4. While another chat waits, a chat has at most two long jobs running, two short ones, and four in all. Short is a command that took under a minute last time, or that `--minutes 1` stops after one; what runs on after its minute counts as long. When nobody else waits, a chat may have every place.

A chat is one conversation with an agent, in whatever worktrees it and its helpers work: Claude Code and Codex name it in `CLAUDE_CODE_SESSION_ID` and `CODEX_THREAD_ID`, any other program can do so in `PC_RUN_CHAT`, which goes before those two. Only a hash of it goes to the PC. Where no name is set, as in your own terminal or in a script, each worktree counts by itself.

The next job starts when there is enough for it beside those that run:

- **Processors:** a command that took under a minute last time counts as one, a longer one as what it used last time, a new one as one. A running job counts as what it uses, never more than was expected. One short command may always run beside the long ones. While they run, each job gets the same share of the processors, however many threads it has.
- **Memory:** what the command needed last time, 700 MB for a new one. If running jobs take so much more that the guest is nearly out of memory, the one that is furthest above what was expected of it begins again and gets the room it needed (an urgent or `--first` one only when there is no other); after three such cuts it ends with 75.
- **Disk:** at least 4 GB and 50,000 files free on the work disk.

When there is not enough for the next job, a smaller one that fits goes before it, but not for ever: a job that has waited over 10 minutes keeps its room after two more minutes.

`pc-run --status` says what the next job waits for. [queue-cases.json](../queue-cases.json) has each rule as an example; the tests ask the queue all of them.

## config.json

`~/.config/pc-run/config.json`. Only `ssh` is required. Every value is checked before use; a wrong one or an unknown key is named.

| Key | Default | Meaning |
| --- | --- | --- |
| `ssh` | required | ssh alias of the PC |
| `vm` | `PC-Run` | name of the virtual machine |
| `folder` | `C:/PC-Run/run` | Windows folder of `pc-run`, no spaces; `--remove` deletes it |
| `image` | `C:/PC-Run/Ubuntu.vhdx` | system image, outside `folder` |
| `account`, `home` | `runner`, `/home/runner` | guest account for jobs; must match the image |
| `instance_id` | `pc-run` | cloud-init instance id of the boot CD |
| `processors` | `4` | virtual processors of the guest |
| `memory_gb` | `5` | the least memory of the guest; with less it does not start |
| `memory_most_gb` | `8`, or `memory_gb` when that is more | the most memory of the guest. Each start takes, in whole GB, what is free less `memory_free_gb`, or less the largest `memory_gb` of the `neighbours` when that is more |
| `memory_free_gb` | `4` | memory that stays free on the PC when the guest starts |
| `commit_free_gb` | `4` | the same for what Windows can still promise to programs (its commit limit). Less lets a guest start on a PC whose programs reserve much; the programs then get less. A neighbour's memory is always kept free in both |
| `disk_free_gb` | `80` | free disk needed to start the guest |
| `processors_alone` | `[4, 2]` | `[a, b]`: jobs get what keeps at most `a` processors of the PC in use, but at least `b`; when no neighbour runs. `b` not above `a` nor `processors`; jobs never count more than that |
| `processors_beside` | `[3, 1]` | the same while one of the `neighbours` runs; without neighbours it never applies. Other VMs only count with the processors they use |
| `relay_port`, `guest_port` | `47501`, `5001` | loopback port on the PC, socket port of the guest |
| `pause_file` | `pc-run-pause.json` | the file with which the owner of the PC [pauses the jobs](tray.md): a name in the home folder of the account there, or a full Windows path that ends with `.json`, without spaces and outside `folder`; `""` turns it off |
| `tray_port` | `0` (off) | loopback port on the PC where every program there can read the [list of jobs](tray.md#who-can-see-the-jobs) |
| `layer_folder` | `~/.cache/pc-run/layers` | where layers are built |
| `build_local` | `[]` | hosts in your local network, `HOST` or `HOST:PORT`, that a layer build may reach: [the network](connect-a-project.md#the-network-while-packages-are-built) |
| `build_proxy` | `""` | `http://HOST:PORT` of a proxy through which layer builds reach the internet; without a password |
| `here` | `[]` | words put before a `--here` command, such as your own job queue |
| `heavy` | `[]` | more programs or script paths that `--belongs` counts as heavy |
| `neighbours` | `[]` | up to 8 other VMs that go first: `{"vm"}`, or with `folder`, `files`, `memory_gb`: a new file there announces a start that wants that memory, and the guest makes room |

After a change: `pc-run --refresh`, and for `neighbours`, `tray_port` and the settings for memory also `pc-run --setup`. `pause_file` counts at once. Before you change `vm` or `folder`, run `pc-run --remove`; set up again afterwards. More: [When the guest renews itself](#when-the-guest-renews-itself).

The variable `PC_RUN_LAYER_MEMORY` (default `700m`) limits the memory of a layer build.

## environments.json

`~/.config/pc-run/environments.json`. Each key is the name of an environment: it starts with a small letter and has at most 31 small letters, digits and dashes. [Connect a project](connect-a-project.md) has complete examples.

| Key | Default | Meaning |
| --- | --- | --- |
| `repositories` | `[]` | list of `owner/name` (GitHub) or `host/owner/name` that may use this environment |
| `trust_main` | `false` | `true`: read for secrets only what differs from main |
| `keep` | `[]` | file patterns that never go to the PC; capital letters do not count |
| `send` | `[]` | patterns of committed files that may go although the name looks secret or like data; capital letters count; an exact path also passes the content check |
| `env` | `{}` | variables for every job |
| `prepare` | `""` | command before each job |
| `pictures` | `""` | command before the job's command when `--pictures` is used |
| `start` | `""` | command that starts what a job needs beside it, such as a database |
| `layer.recipe` | the environment's name | how the packages are put together: `npm`, `pnpm`, `pip` and `uv` come with `pc-run`; any other name is a file of yours, `~/.config/pc-run/layers/<name>.sh` |
| `layer.inputs` | required in `layer` | files a layer is made from |
| `layer.reads` | `[]` | more files the recipe reads; a change does not outdate the layer. A lock file belongs into `inputs`; here it is refused with those four recipes. Of a folder, here and in `inputs`, `npm`, `pnpm`, `pip` and `uv` get only the `.patch` and `.diff` files; a recipe of your own gets all |
| `layer.mounts` | `[]` | folders below `/opt` or `/usr` that the layer provides |
| `layer.hosts` | `[]` (all public addresses) | only for a recipe of your own: the hosts from which it may download |
| `base` | `false` | the one environment with a prepared checkout; not together with `layer` |
| `dependencies.paths` | `[]` (everywhere) | base only, like all `dependencies`: where to look for files that decide about packages |
| `dependencies.names` | `package.json`, lock files of npm, pnpm and yarn, `pnpm-workspace.yaml`, `.nvmrc`, `.pnpmfile.cjs`, `.npmrc` | their file names |
| `dependencies.folders` | `["patches/"]` | folders that count as a whole |
| `dependencies.pin` | `""` (no check) | local file with the dependency hash of the image (`--refresh` prints the hash on a mismatch) |
| `dependencies.ignore` | `{}` | top-level keys of a JSON file that decide no package, by file name: `{"package.json": ["exports"]}` |
| `generators_ignore` | `[]` | base only: if only such files changed, `prepare` is not run again |

## .pc-run.json

A project may have this file in its root, all keys optional: `environment` (when several are approved), `prepare` (a command before each job, at most 10 minutes, instead of the environment's), `env` (variables). It cannot approve the project.

## Layers

The guest is offline, so a job cannot install anything. A layer is one read-only disk with a project's packages and its main branch. `pc-run --layer NAME` makes it, and the next `pc-run --refresh` brings it into use. How it is made says a recipe: `"recipe"` in the entry names one that comes with `pc-run` (`npm`, `pnpm`, `pip`, `uv`), and without that key it is your own file `~/.config/pc-run/layers/NAME.sh`. A file of yours with the name of one of ours goes before it.

The recipe runs in a throwaway Docker container on the Linux machine. It gets no folder of that machine, no secret and no Docker socket, and it has no network: a small proxy (`door.py`) lets it reach http and https on public addresses, [for the recipes that come with `pc-run` only on the hosts that you agreed to](connect-a-project.md#the-network-while-packages-are-built). It has 60 minutes and 16 GB. **Code of the packages may still run in it.** The shared part (`layers/common.sh`) turns off install scripts and npm packages from git, and pnpm runs no pnpmfile unless the entry names one itself. But a package manager may have other ways.

`npm`, `pnpm`, `pip` and `uv` take only lock files with a checksum for each package, or for the package in whose archive it is listed; otherwise nothing is built, and the message names the package. `fetch_node` wants the sha256 of the Node archive. A job whose `inputs` differ from the layer's is refused; of a `package-lock.json` the project's own version number does not count. A `package.json` counts as a whole, so name it in `reads` and only the lock file in `inputs`.

### The yes to packages

What you agreed to stands in `~/.config/pc-run/agreed.json`: the `"layer"` of the entry, the commit, the lock files, the hosts and the kinds of files. A build asks again when

- packages would come from another host, or a file of another kind would go into the build,
- the `"layer"` of the entry changed,
- the commit is not on main, or is older than the one of the packages on the PC,
- a lock file changed after the yes and nothing has been built from what it was about.

Without a terminal it ends with 78 and prints the command. A recipe of your own is not asked about: you wrote it.

### Without a layer

The other way is one environment with `"base": true`: the guest checks out its main once per boot and runs `prepare` there, with packages that are already in the system image. Run `--refresh` for it inside a clone of that repository.

## When the guest renews itself

Run `--refresh` again after you change either file or update `pc-run`; only `repositories`, `keep`, `send` and `trust_main` count at once without it, for all that is sent from then on. What was sent before stays as it is: after a stricter `keep` or `send`, `pc-run --layer NAME` makes a new layer, and `--refresh` a new boot CD for the environment with `base`. `pc-run` names both when they are needed. Run `--setup` again after an update of `pc-run`, and after you change `neighbours`, `tray_port` or a setting for memory: the relay knows them too, and a new one comes at the next start of the guest.

After a `--refresh` the running guest goes on and takes every command whose environment did not change. It restarts when it is through. When all running jobs are known to end within 2 minutes, only urgent commands and those that took under a minute last time start beside them, for at most 3 minutes; if it is not through by then, everything goes on and it tries again 5 minutes later. A command that needs the renewed guest waits up to 25 minutes. Once it has waited 10, the old guest makes room also when nobody knows how long its jobs take, unless one is known to need more than 3 minutes. A change of `agent.py` or `launch.sh` counts for every environment.

## Which folders are refused

`--setup` and every start of the guest refuse a `folder` or `image` that another account of the PC owns or may change, and folders on the way that it may rename. Windows lets every account change what is made directly below `C:\`, so let `--setup` make the folder; one that you made by hand is refused.
