# Connect a project

This page takes a project of yours from nothing to its first test run on your PC. It assumes that `pc-run` is installed as in the [README](../README.md#install-first-job-undo): `pc-run --check` finds nothing missing but an approved repository.

- [What it is for](#what-it-is-for) · [The idea](#the-idea) · [Approval](#approval) · [What travels](#what-travels)
- [First project](#the-first-project), with examples: [no packages](#example-no-packages), [npm](#example-node-with-npm), [pnpm](#example-node-with-pnpm), [Python](#example-python), [your own recipe](#a-recipe-of-your-own)
- [Watch it](#watch-it) · [Second project](#the-second-project) · [Disconnect](#disconnect) · [Errors](#errors-you-meet-first)

## What it is for

You work in a git repository on a Linux machine: a small server, a laptop, a box where coding agents run. Its tests are too heavy for that machine. You also own a Windows PC that is idle most of the day. `pc-run -- npm test` runs the tests there and shows the output here, as if they had run here. You need not commit or push first.

It is **not** for you when

- the tests need the internet, or a service in your network. A job has no network at all;
- the tests need Windows, macOS, Docker or a graphics card. Jobs run on Ubuntu 24.04, x86-64;
- one command needs more than 2300 MB of memory, 6 GB of disk or 60 minutes;
- the project has no `origin` address, or not one of the [accepted forms](#errors-you-meet-first);
- several people without access to your PC should use it. It is made for one Linux machine and one PC.

## The idea

```
 your Linux machine                          your Windows PC
 ------------------                          ---------------
 worktree of the project                     a virtual machine without a network
   |                                           |
   |  1. is this repository approved?          |
   |  2. leave out keys, .env, unknown files   |
   |  3. send the rest  ---------------------> |  4. run the command in a sandbox,
   |                                           |     beside the packages of the project
 terminal <----- output and exit code -------- |  5. throw the job's copy away

 packages (npm, pip) take another way, once per change of the lock file:
 container on the Linux machine --> one read-only disk, the "layer" --> PC
```

Two words come back all the time:

- An **environment** is an entry in `~/.config/pc-run/environments.json` on the Linux machine. It says which repositories may use it, which files stay, which variables a job gets, and whether there are packages.
- A **layer** is a read-only disk with the packages of one environment. A job cannot install anything because it is offline, so the packages have to be there before. A project without packages needs no layer.

## Approval

Your files leave your machine and lie on another computer. Commands that an agent or a package wrote can read them there. So `pc-run` sends nothing of a repository until you have allowed that repository.

**Approved** means: its name stands under `"repositories"` in the environments file. By writing it there, or by the `yes` that lets `pc-run --connect` write it, you say that you looked at which files will travel and that they may. Nothing else does it, and no file in the repository can do it.

What you approve is wider than it may seem:

- every branch, worktree and clone on this account whose `origin` is that repository;
- files that somebody adds later. The rules below still hold back what looks secret;
- everybody and everything that can run commands under your account, agents too.

It does not mean that the code is safe. The sandbox has to hold whatever runs in it; see [Threats and defences](../README.md#threats-and-defences).

## What travels

| Goes | Stays |
| --- | --- |
| files that git knows, as they are now, with your uncommitted changes | files that git ignores |
| the same files as in your last commit, and as in the commit where your branch left main | names that look secret: `.env*` (also `.env.example`), `.npmrc`, `*.pem`, `*.key`, `credentials.json` and more |
| new files that are source code by their name (`.js`, `.ts`, `.py`, `.rs`, `.go`, `.sh`, `.sql`, `.css`, `.html`, `.md`) | any other new file, until you `git add` it, or `git add -N` it |
| with a layer: all files of main, once, when the layer is made | files with a private key or a known kind of token in them |
| | copies of files that stay, and everything that you name in `"keep"` |

Two surprises. A file that your branch deleted still goes, because main had it. And a password in an ordinary sentence is not recognised: name such files in `"keep"`. The exact rules and their gaps are in [SECURITY.md](../SECURITY.md).

### See it before anything is sent

In the root of the project:

```sh
pc-run --look
```

```
example/shop is not approved: nothing of it goes to the PC before an environment names it
This only looks: nothing is sent, nothing starts on the PC.

GOES with each job: 214 files, 3.3 MB with the versions of your last commit and of the place where your branch left main
    120  1.2 MB     src/
     61  310.4 KB   test/
     21  1.7 MB     data/
     12  48.0 KB    in the top folder

LOOK AT THESE before you let them go:
  data/orders-2025.csv (a table, 1.6 MB)
A password in a sentence, or a customer's name in a note, is found by nobody but you.

STAYS here: 3 files
  .env.example (looks secret)
  test/key.py (holds a token)
  and until git knows them (git add -N <file>), new files that are no source by their names:
  notes.txt
What git ignores stays too and is not listed. Of a submodule only the id of its commit goes.

LAYER: a project with packages also has one. Beside them it holds all 212 files of main 1a2b3c4d5. They go once, when it is made, and stay on the PC until the next one takes its place.
```

It needs no approval, no PC and no finished installation. It sends nothing and leaves no file. `--verbose` names every file. The part under LOOK AT THESE goes by names and sizes: tables, databases, dumps, archives, recordings and files from 1 MB. The size is that of the largest version that goes, and what only the layer takes from main has a list of its own there. It cannot know what your notes say.

For an approved repository it counts with the `"keep"` and `"send"` of its environment, so run it again after you changed them. They hold for all that is sent from then on. A layer that is on the PC already still has the files of before: when that makes a difference, `--look` says ATTENTION and each job says it too, and `pc-run --layer shop`, then `pc-run --refresh`, bring a new one. The old one is deleted when the virtual machine starts after that.

## The first project

The project here is `example/shop` on GitHub. In its folder, at a terminal:

```sh
pc-run --connect
```

It goes through these steps with you:

1. It shows the lists of `--look`.
2. **Must one of these files stay here?** Type a pattern, such as `customers/*` or `*.csv`, and Enter. It says which files that holds back. An empty line goes on.
3. **What does it need on the PC?** It offers a layer for each lock file it finds, an entry without packages, and to join an entry that is there. Type the number. It does not choose for you, also when there is only one lock file.
4. It shows the entry, and the recipe if there are packages. Only the word `yes` writes it to `~/.config/pc-run/environments.json`; the file from before stays beside it.
5. With packages it asks once more, **before it builds them and sends them**, with all files of main, to the PC. That needs Docker and takes minutes. If you say no, it names the commands for later.
6. It runs `--refresh`, so that the virtual machine knows the entry.

Then, in the folder where you would run it anyway:

```sh
pc-run -- npm test
```

```
pc-run: the guest on the PC sleeps, starting it
...the output of your tests...
pc-run: exit 0 | 12.3 s on the PC, 4.1 s around it | 410 MB memory | 1 files of the project stayed here
```

Read that last line. A test that does not find its file may skip itself, and the run is green without it.

Without a terminal, for example when an agent runs it, `--connect` prints the same and writes nothing. `pc-run --connect NAME` gives the environment a name; without one it is made from the repository's.

### By hand

`--connect` never writes `"send"`, and it does not change an entry that is there. The same steps with an editor, for an environment `shop`:

1. **Look at the files**: `pc-run --look`. Decide what has to stay.

2. **Write the entry** into `~/.config/pc-run/environments.json`; the examples below have complete entries. From the moment it is there, a job can send files. If agents work on this machine too, `pc-run --pause 30 connecting` before it keeps them waiting, and `pc-run --resume` ends that.
   - `"repositories"`: `owner/name` on GitHub, `gitlab.com/owner/name` or `git.example.org/owner/name` elsewhere. If you are not sure: `pc-run --look` names it in its first line.
   - `"keep"`: patterns for the whole path from the root. `*` also matches `/`, and capital letters count: `customers/*` is everything below that folder, `*.csv` every such file, `data.csv` only the one in the root.
   - `"send"`: only for a committed file that looks secret and is not, such as `.env.example`. The exact path also turns off the search for keys in that file, so read it first.

3. **Look again**: `pc-run --look` now counts with the entry. Change `"keep"` and `"send"` until it is right; both count at once for what is sent. If there is a layer already, make it again after such a change (step 4): it holds the files that went before.

4. **Make the layer**, if the project has packages. For npm, pnpm, pip and uv the recipe comes with `pc-run`: `"recipe"` in the entry names it. For anything else write [your own](#a-recipe-of-your-own). Then, in the project, `pc-run --layer shop`. This sends main and the packages to the PC, without asking; `not in the layer:` names what stayed. It needs Docker and the internet on the Linux machine. These four recipes were tried with small sample projects only: if yours fails, tell us with the end of `build.log`.

5. **`pc-run --refresh`** gives the virtual machine the new entry. Do it after every change of an entry and after every new layer. Without it jobs go on with the old variables and packages; each job then says so.

### Example: no packages

For shell scripts, Python's own `unittest`, Node's own `node --test`. The guest has bash, git, Python 3.12 and Node 24. The entry `plain` is in the file from the start; it needs only the name:

```json
{
  "plain": {
    "repositories": ["example/scripts"],
    "keep": ["customers/*"],
    "env": {
      "PATH": "/opt/node/bin:/usr/local/bin:/usr/bin:/bin",
      "CI": "true",
      "PYTHONDONTWRITEBYTECODE": "1"
    }
  }
}
```

```sh
pc-run --refresh
pc-run -- python3 -m unittest
```

### Example: Node with npm

The entry. It stands beside `plain` in the same file:

```json
{
  "shop": {
    "repositories": ["example/shop"],
    "keep": [],
    "layer": {"recipe": "npm", "inputs": ["package-lock.json"], "reads": ["package.json"]},
    "env": {
      "PATH": "/home/runner/project/node_modules/.bin:/opt/node/bin:/usr/local/bin:/usr/bin:/bin",
      "CI": "true"
    }
  }
}
```

A change of a file in `inputs` makes the layer old, and jobs are refused until there is a new one. `reads` are files that the recipe needs too, but whose change does not count. `package.json` belongs there: the lock file already repeats its dependencies, and nobody wants a new layer for a changed script.

In the project:

```sh
pc-run --layer shop
pc-run --refresh
pc-run -- npm test
```

- The lock file has to be on `origin/main`. To take another commit: `pc-run --layer shop --from HEAD`.
- Install scripts of packages are turned off. A package that compiles or downloads something while it is installed is not complete.
- A package from a git repository (`github:...`, `git+ssh:...`) is refused with `EALLOWGIT`: npm would prepare it by that repository's own settings. If you trust it, take a recipe of your own with `export npm_config_allow_git=all` after the first line that begins with a dot.
- The container that installs reaches the internet **and your local network**, see [below](#the-network-of-the-container). Code of a package may run there in spite of all that; it sees the files named in the entry and no other file of your machine.
- `.npmrc` stays on your machine, so a private registry does not work, nor does a setting in that file.
- Another version of Node: [a recipe of your own](#a-recipe-of-your-own), with `fetch_node` with `/opt/env/node` as folder and the sum from nodejs.org, and `hand_over /opt/env` as the last line; in the entry `"mounts": ["/opt/env"]` inside `layer`, and `/opt/env/node/bin` in the place of `/opt/node/bin`.
- Workspaces: name the `package.json` of each workspace in `reads`, one by one; patterns do not work there.
- A lock file in a subfolder: `"inputs": ["web/package-lock.json"]`, `"reads": ["web/package.json"]`, and `/home/runner/project/web/node_modules/.bin` in `PATH`. Several lock files are fine too.

### Example: Node with pnpm

The guest has no pnpm, so the layer brings it (10.34.10), in `/opt/env`:

```json
{
  "shop": {
    "repositories": ["example/shop"],
    "keep": [],
    "layer": {
      "recipe": "pnpm",
      "inputs": ["pnpm-lock.yaml"],
      "reads": ["package.json", "pnpm-workspace.yaml"],
      "mounts": ["/opt/env"]
    },
    "env": {
      "PATH": "/home/runner/project/node_modules/.bin:/opt/env/bin:/opt/node/bin:/usr/local/bin:/usr/bin:/bin",
      "CI": "true",
      "npm_config_manage_package_manager_versions": "false"
    }
  }
}
```

The last variable keeps pnpm from downloading the version that `packageManager` names, which fails offline. A line `managePackageManagerVersions: true` in `pnpm-workspace.yaml` counts more than the variable: the layer is built, but `pnpm` itself then fails in the guest. It is pnpm's default, so take the line out. Then `pc-run --layer shop`, `pc-run --refresh`, `pc-run -- pnpm test`. If pnpm itself makes trouble, call the tool: `pc-run -- vitest run`.

- Name the `package.json` of each workspace in `reads`, and the folder `patches` in `inputs` if there is one.
- The lock file has to be of version 9.0, as pnpm 9 to 11 write it. For another one, or another pnpm, make [a recipe of your own](#a-recipe-of-your-own) from `pnpm.sh`.
- A project with a `.pnpmfile.cjs` needs that file in `inputs` too. It is code of the project and runs in the container. Without it no pnpmfile runs, also none from `configDependencies` in `pnpm-workspace.yaml`; when the lock file was made with one, pnpm then stops with `ERR_PNPM_LOCKFILE_CONFIG_MISMATCH`.

### Example: Python

The guest has Python 3.12, without pip and pytest. The layer brings a virtual environment in `/opt/env`:

```json
{
  "tools": {
    "repositories": ["example/tools"],
    "keep": [],
    "layer": {"recipe": "pip", "inputs": ["requirements.txt"], "mounts": ["/opt/env"]},
    "env": {
      "PATH": "/opt/env/venv/bin:/usr/local/bin:/usr/bin:/bin",
      "PYTHONPATH": "/home/runner/project/src",
      "PYTHONDONTWRITEBYTECODE": "1",
      "CI": "true"
    }
  }
}
```

With a `uv.lock` it is `"recipe": "uv"`, `"inputs": ["uv.lock"]` and `"reads": ["pyproject.toml"]`, with the `pyproject.toml` of each member of a workspace. The layer then holds all extras and groups.

The recipe `pip` takes only lines of the form `NAME==VERSION` with a sha256 hash, for all packages, also those that others pull in and `pytest` itself. Let a tool write the file, and commit it:

```sh
uv pip compile requirements.in --generate-hashes --python-version 3.12 --python-platform x86_64-unknown-linux-gnu -o requirements.txt
```

```sh
pc-run --layer tools --from HEAD   # HEAD, because the new file is not on main yet
pc-run --refresh
pc-run -- pytest
```

- Several files are fine: all of them in `inputs`.
- A package without a ready wheel for Linux and Python 3.12 cannot be installed this way.
- Your own project is not installed. `PYTHONPATH` makes it importable: here from `src`; without a `src` folder use `/home/runner/project`.

### A recipe of your own

For another package manager, another version of Node, or a program that the guest lacks. It is a bash script that runs in a container with Ubuntu 24.04, which reaches the internet and your local network, and it lies in `~/.config/pc-run/layers/`, with the name of the environment or the one in `"recipe"`. Start from one that comes with `pc-run`:

```sh
mkdir -p ~/.config/pc-run/layers
cp ~/.local/libexec/pc-run/layers/npm.sh ~/.config/pc-run/layers/shop.sh   # and "recipe" out of the entry
```

- `$given` has the files that `inputs` and `reads` name, and nothing else of your project.
- What it leaves in `$HOME` and in the folders of `"mounts"` (below `/opt` or `/usr`) is the layer. `hand_over /opt/env` at the end hands them over.
- `layers/common.sh` has functions for the rest: `get` and `fetch_node` download with a checksum, `wheels` installs Python packages with hashes, `carry` takes along a program of Ubuntu.

### The network of the container

Only the building of a layer uses it; the jobs on the PC have no network. The container reaches what your Linux machine reaches: the internet, your local network, a VPN, services of the machine itself that listen on the network, and in a cloud 169.254.169.254, where the machine's own keys can be had. A package manager needs only the internet, so these rules of the firewall are meant to close the rest:

```sh
for net in 169.254.0.0/16 10.0.0.0/8 172.16.0.0/12 192.168.0.0/16 100.64.0.0/10; do
    sudo iptables -I DOCKER-USER -i br-+ ! -o br-+ -d $net -m conntrack --ctstate NEW -j DROP
done
sudo iptables -I INPUT -i br-+ -m conntrack --ctstate NEW -j DROP   # the machine itself
```

- **We have not tried them.** Look afterwards whether a layer still builds.
- The first ones follow [Docker's page on iptables](https://docs.docker.com/engine/network/firewall-iptables/): what passes through the machine goes through the chain `DOCKER-USER` before Docker's own rules. The page says nothing of connections from a container to the machine itself. Those go through `INPUT` by the way iptables works in general; that rule is ours.
- Only new connections are dropped. Without `--ctstate NEW` the answers of a container with a published port would be lost too.
- They hold for every network whose interface begins with `br-`: those that `pc-run`, `docker network create` and Docker Compose make, and also other bridges of that name on your machine. What containers there need of your network or of the machine has to be let in by a rule before these.
- They are for Docker's usual way, with iptables. With `"firewall-backend": "nftables"` (since Docker 29, experimental) [there is no `DOCKER-USER`](https://docs.docker.com/engine/network/firewall-nftables/), and such rules go into a table of your own.
- They are gone after a restart; your distribution has a way to keep them (`iptables-persistent` on Debian and Ubuntu).
- When names are not found afterwards, your name server is in the local network and may be asked from the container's own network: let in port 53 to it, with `-I` after the others so that it stands first.
- They are for IPv4. A network that `pc-run` makes has no IPv6 unless you changed Docker's defaults.

## Watch it

`pc-run --status` shows what runs and what waits, for all projects:

```
PC: 13.2 GB memory free, 138 GB disk free; other guests running: none
PC-Run guest: Running, 6 GB of memory
jobs: 1 running (at most 8, 4.0 processors for them now), 1 waiting
  running  shop: npm test, 33 s
    1. tools: pytest, waiting 5 s
```

The name in front is the folder of your worktree.

**In the tray of the PC: not yet.** To keep the PC free for a while: `pc-run --pause` on the Linux machine.

## The second project

Nothing is installed again: `pc-run --connect` in the second project, or a new entry in the same file.

- **Without packages:** its name can join `"repositories"` of `plain`. `keep`, `send` and `env` then hold for all projects in that entry.
- **With packages:** an entry of its own, under a new name. A layer belongs to one environment and is made from one repository, so two projects cannot share it.

Projects do not see each other's files or packages. They share the queue, the memory and the disk of the guest.

A repository may stand in several entries. The first one in the file counts, unless the project names another in a file `.pc-run.json` in its root: `{"environment": "shop"}`. That file can choose only among entries that name the repository.

## Disconnect

```sh
pc-run --forget shop
```

It shows what would go: the entry, the files of the layer on the Linux machine, and the layer on the PC, which holds your packages and all files of main. Then it asks. Other projects keep theirs; your own recipe stays. When another entry names the same repository, that entry still lets it go to the PC; `--forget` says so before it asks.

- For one repository of an entry that several share: `pc-run --forget example/scripts`. The entry stays for the others.
- If the virtual machine runs and uses the layer, that file stays for now, and `--forget` says so. Again after 4 idle minutes.
- Two things stay on the PC until the virtual machine starts the next time: its work disk (`work.vhdx`) with what jobs left there, and the boot CD (`seed-*.iso`) with the old entry, for an environment with `base` also with its main. `pc-run --off` deletes the work disk now, and cuts the jobs of **all** projects. `pc-run --remove` deletes all of it, for all projects.
- It needs the PC. If the PC is off and you only want to stop the project: take its name out of `"repositories"` in `~/.config/pc-run/environments.json`. From then on it is refused.

To remove `pc-run` as a whole: [Undo](../README.md#undo).

## Errors you meet first

Not sure what is wrong? `pc-run --check` goes through the installation and names the first thing that is missing, with the command that mends it.

Every message of a job starts with `pc-run:`. Where it says "Try again for a while" the PC is off or full, and `--wait 20` helps. Everywhere else only the step helps that the message names.

| Message | What to do |
| --- | --- |
| `refused: no approved environment for this repository (example/shop): …` | `pc-run --connect` in the project, at a terminal |
| the same with `it has no origin` | `git remote add origin https://github.com/OWNER/NAME.git`, with the address that the project has or will have. `pc-run` does not contact it |
| the same with `an alias of ~/.ssh/config` | An origin such as `git@work:example/shop.git` does not say which server that is. The message has two commands: the first puts the server's name into the origin, the second keeps git at your alias: `git remote set-url origin git@github.com:example/shop.git` and `git config url.git@work:.insteadOf git@github.com:` |
| the same with `not at an address of the form …` | `git remote -v`, then `git remote set-url origin …` to one of the forms in the message |
| `refused: environments.json is not valid JSON: …` | Usually a comma too many or too few; the message has the line |
| `refused: environments.json, shop: unknown key …` | A typing mistake; the message lists the known keys |
| `the guest does not know the environment shop yet`, `pc-run is not set up here yet` | `pc-run --refresh` |
| `the entry shop, its layer or pc-run itself changed after the last --refresh …` | The job runs, with the old variables and packages. `pc-run --refresh` brings the new ones |
| `the guest is not set up on the PC (pc-run --setup)` | `pc-run --setup` |
| `the base image … is not on the PC` | Step 3 of the [installation](../README.md#install-first-job-undo) |
| `the PC is off, asleep or not reachable` | Wake it. Then `ssh -o BatchMode=yes my-pc exit`, with your alias, has to work without a question |
| `the PC is full: … GB of memory free, the guest needs 9` | Close something on the PC, or wait: `pc-run --wait 30 -- …` |
| `the packages of shop are not on the PC yet (pc-run --layer shop, then --refresh)` | Do both, in this order. If it says `but the guest does not know them yet`, only `--refresh` is missing |
| `the layer was not built: there is no recipe shop.sh in …` | `"recipe"` is missing in the entry, or your own file has not the name of the environment |
| `the layer was not built: the recipe failed (exit …)` | The end of its output follows. With `out of memory`: `PC_RUN_LAYER_MEMORY=2g pc-run --layer shop`. All of it is in `~/.cache/pc-run/layers/shop/build.log` |
| `not NAME==VERSION with a sha256 hash: …` | Make `requirements.txt` with hashes, see [Python](#example-python) |
| `refused: main has no package-lock.json. …` | The message says what helps: `--from HEAD` when your last commit has it, else commit it. If it stays here because it holds a token, take the token out |
| `refused: this clone has no origin/main, origin/master or origin/HEAD` | `git fetch`, or `--from HEAD` with `--layer` |
| `Docker is not here …`, `mksquashfs 4.5 or later is not here` | Only for projects with packages; the message has the command |
| `refused: the packages on the PC are made from another package-lock.json. …` | Your branch has other packages. If this command does not need them: `--old-deps`. Else `pc-run --layer shop --from HEAD`, then `--refresh`; the other branches are then refused |
| `not sent, git does not know it: sample.json …` | `git add -N sample.json`, if it may go |
| `… (looks secret)` for a harmless committed file | Read it, then its exact path into `"send"` of the entry. `--connect` never does that |
| `… command not found` | The guest has little installed. Is the program's folder in `PATH` of the entry, and did you `--refresh`? |
| `ENOTFOUND`, `EAI_AGAIN`, `Could not resolve host` | The command wants the internet. It has none; the packages belong into the layer |
| exit 137, `the job used all of its memory` | More than 2300 MB. Fewer workers, or a part of the tests |
| exit 124 | Longer than 15 minutes: `--minutes 40`, at most 60 |

All options and exit codes: [README](../README.md#daily-use).
