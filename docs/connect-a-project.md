# Connect a project

Your tests run on the PC after three commands. This page explains them, then has complete examples for npm, pnpm and Python.

[Русский](ru/connect-a-project.md)

It assumes that `pc-run` is [installed](install.md).

- [The three commands](#the-three-commands)
- [What goes to the PC](#what-goes-to-the-pc)
- [Two words you will meet](#two-words-you-will-meet)
- Examples: [no packages](#example-no-packages), [npm](#example-npm), [pnpm](#example-pnpm), [Python](#example-python), [something else](#a-recipe-of-your-own)
- [When your packages change](#when-your-packages-change)
- [A second project](#a-second-project), [disconnect](#disconnect)
- [By hand, without questions](#by-hand-without-questions)
- [The network while packages are built](#the-network-while-packages-are-built)

## The three commands

In the folder of your project:

```sh
pc-run --look        # 1. which files would go, and which stay
pc-run --connect     # 2. the same list, then a few questions
pc-run -- npm test   # 3. your tests, on the PC
```

**1. `--look`** sends nothing and starts nothing. It works before anything is connected, even without a PC. Look for files that should not leave your machine:

```
GOES with each job: 6 files, 40.0 KB with the versions of your last commit and of the place where your branch left main
...
LOOK AT THESE before you let them go:
  customers.xlsx (a table, 0.0 KB)
...
STAYS here: 3 files
  .env.local (looks secret)
  prices.csv (may hold data)
  and until git knows them (git add -N <file>), new files that are no source by their names:
  notes.txt
```

`LOOK AT THESE` goes by names and sizes: tables, databases, dumps, archives, recordings and big files. The most usual of them stay by themselves, as `(may hold data)`: when your tests need one, [name it in `"send"`](#by-hand-without-questions). What your notes say it cannot know. `--look --verbose` names every file.

**2. `--connect`** asks you, at a terminal:

| It asks | You answer |
| --- | --- |
| Must one of these files stay here? | A pattern such as `customers/*` or `*.xlsx`, and it shows what that holds back. Enter when there is nothing more |
| What does it need on the PC? | The number of the line that fits: packages by npm, pnpm, pip or uv, or no packages |
| Type yes to write it | `yes`, after you have read the entry and, with packages, how many come from which hosts. Until then nothing is written |

That one yes also builds the packages here in Docker and sends them to the PC, with all files of your main branch. It can take minutes. When your lock file is not on main yet, it takes your last commit. If something fails on the way, such as a PC that is off, `pc-run --connect` goes on from there without a new question.

**3. `pc-run -- <command>`** is what you use from then on. Write your command as you always do, in the folder where you always run it. The last line sums up:

```
pc-run: exit 0 | 12.3 s on the PC, 4.1 s around it | 410 MB memory | 1 files of the project stayed here
```

Look at its end the first time. A test that misses a file may skip itself, and then the run is green without it. If a harmless new file stayed, `git add -N <file>` makes git know it, and it goes.

## What goes to the PC

| Goes | Stays |
| --- | --- |
| files that git knows, as they are now, with your uncommitted changes | files that git ignores |
| new source files (`.js`, `.ts`, `.py`, `.rs`, `.go`, `.sh`, `.sql`, `.css`, `.html`, `.md`) | any other new file, until you `git add` it, or `git add -N` it |
| the same files as in your last commit, and as in the commit where your branch left main | names that look secret: `.env*` (also `.env.example`), `.npmrc`, `*.pem`, `*.key`, `credentials.json`, `token.json`, `cookies*.txt` and more |
| with packages: all files of main, once, when the packages are built | files with a private key or a known kind of token in them |
| | names that may hold data: `*.csv`, `*.db` with what belongs to it (`*.db-wal`), `*.sqlite*`, `*.dump`, `*.wav`, `*.mp3`, `*.m4a`, also packed (`people.csv.gz`); of `*.sql` only dumps: by their name, packed, or with rows in them |
| | copies of files that stay, and everything that you name in `"keep"` |

Two surprises:

- **A file that your branch deleted still goes**, because main had it.
- **A password in an ordinary sentence is not recognised.** Nor is a customer's name. Name such files when `--connect` asks.

The exact rules and their gaps are in [SECURITY.md](../SECURITY.md#what-stays-on-your-machine).

**What your yes means.** From then on every branch, worktree and clone of this repository on your account may go to the PC, also files that somebody adds later, and every program that runs under your account can start it. No file in the repository can give that yes, only you.

## Two words you will meet

- An **environment** is your project's entry in `~/.config/pc-run/environments.json`: which repository it is, which files stay, which packages and variables it needs. `--connect` writes it for you.
- A **layer** is a read-only disk on the PC with the project's packages. The virtual machine has no internet, so `npm install` cannot work there; the packages have to be there before. A project without packages needs no layer.

After you change an entry or build a layer, `pc-run --refresh` tells the virtual machine. `--connect` does that by itself, and a job says when it is missing.

## Example: no packages

For shell scripts, Python's own `unittest` or Node's own `node --test`. The virtual machine has bash, git, Python 3.12 and Node 24.

```sh
pc-run --connect      # choose "no packages"
pc-run -- python3 -m unittest
```

The entry it writes looks like this:

```json
{
  "scripts": {
    "repositories": ["example/scripts"],
    "keep": ["customers/*"],
    "env": {
      "PATH": "/opt/node/bin:/usr/local/bin:/usr/bin:/bin",
      "CI": "true"
    }
  }
}
```

## Example: npm

```sh
pc-run --connect      # choose "packages by npm from package-lock.json"
pc-run -- npm test
```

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

`inputs` are the files that decide about the packages: when one changes, the layer is old. `reads` are files that the build needs too, but whose change does not matter.

| If your project | then |
| --- | --- |
| has a package that compiles or downloads something while it is installed | that part is missing: install scripts are turned off |
| has a package without a checksum in the lock file, from a git repository (`github:...`) or an address without https | nothing is built, and `pc-run` names it. If you trust it: [a recipe of your own](#a-recipe-of-your-own) with `export npm_config_allow_git=all` after the first line that begins with a dot |
| needs a private registry | without a login: see [the network](#the-network-while-packages-are-built). With one, or with settings from `.npmrc`, it does not work: `.npmrc` stays on your machine |
| has workspaces | name the `package.json` of each one in `reads`, one by one |
| has the lock file in a subfolder | `"inputs": ["web/package-lock.json"]`, `"reads": ["web/package.json"]`, and `/home/runner/project/web/node_modules/.bin` in `PATH` |
| needs another version of Node | [a recipe of your own](#a-recipe-of-your-own) with `fetch_node VERSION /opt/env/node SHA256`, the checksum from nodejs.org, and `hand_over /opt/env` as its last line; in the entry `"mounts": ["/opt/env"]` inside `layer`, and `/opt/env/node/bin` in the place of `/opt/node/bin` |

## Example: pnpm

```sh
pc-run --connect      # choose "packages by pnpm from pnpm-lock.yaml"
pc-run -- pnpm test
```

The layer brings pnpm 10 itself, in `/opt/env`:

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

| If your project | then |
| --- | --- |
| has workspaces | name the `package.json` of each one in `reads` |
| has a folder `patches` | name it in `inputs`; its `.patch` and `.diff` files count, nothing else in it |
| has a `.pnpmfile.cjs` | name it in `inputs`. It is code of the project and runs in the container. Without it pnpm stops with `ERR_PNPM_LOCKFILE_CONFIG_MISMATCH` when the lock file was made with one |
| has `managePackageManagerVersions: true` in `pnpm-workspace.yaml` | take the line out. It counts more than the variable in the entry that turns this off, and offline pnpm cannot download another version of itself |
| has settings in `pnpm-workspace.yaml` that fetch more or from elsewhere, such as `registries` or `configDependencies` | [a recipe of your own](#a-recipe-of-your-own): with ours `pc-run` could not say what gets installed |
| has a lock file that is not of version 9.0 (pnpm 9 to 11) | [a recipe of your own](#a-recipe-of-your-own), made from `pnpm.sh` |

If pnpm itself makes trouble, call the tool: `pc-run -- vitest run`.

## Example: Python

The virtual machine has Python 3.12, without pip and pytest. The layer brings a virtual environment with your packages.

**With `uv.lock`:** `pc-run --connect`, choose uv, done. Its packages have to come from pypi.org.

**With `requirements.txt`:** each package needs its exact version and a checksum, also those that others pull in, and `pytest` itself. Let a tool write the file, and commit it:

```sh
uv pip compile requirements.in --generate-hashes --python-version 3.12 --python-platform x86_64-unknown-linux-gnu -o requirements.txt
git add requirements.txt && git commit -m "pin the packages"
pc-run --connect      # choose "packages by pip from requirements.txt"
pc-run -- pytest
```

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

With uv it is `"recipe": "uv"`, `"inputs": ["uv.lock"]` and `"reads": ["pyproject.toml"]`, with the `pyproject.toml` of each member of a workspace. The layer then holds all extras and groups.

- **Your own project is not installed.** `PYTHONPATH` makes it importable: `/home/runner/project/src`, or `/home/runner/project` without a `src` folder.
- A package without a ready wheel for Linux and Python 3.12 cannot be installed this way.
- Several requirement files are fine: name all of them in `inputs`.

## A recipe of your own

For another package manager, another version of Node, or a program that the virtual machine lacks. A recipe is a bash script that runs once in a container with Ubuntu 24.04. Start from one that comes with `pc-run`:

```sh
mkdir -p ~/.config/pc-run/layers
cp ~/.local/libexec/pc-run/layers/npm.sh ~/.config/pc-run/layers/shop.sh   # named like the environment
```

Take `"recipe"` out of the entry; then the file with the name of the environment counts.

- `$given` has the files that `inputs` and `reads` name, and nothing else of your project. Of a folder it has everything, and a branch can put a program there: `named` gives only the files that the entry names one by one.
- It downloads through a proxy that is set for it, only over http and https and only from public addresses. `"hosts": ["crates.io", "static.crates.io"]` in `layer` narrows that to the hosts you name.
- What the script leaves in `$HOME` and in the folders of `"mounts"` (below `/opt` or `/usr`) is the layer. `hand_over /opt/env` at the end hands them over.
- `layers/common.sh` has functions for the rest: `get` and `fetch_node` download with a checksum, `wheels` installs Python packages with checksums, `carry` takes along a program of Ubuntu. `layers/example.sh` shows them.

## When your packages change

A job whose lock file differs from the one on the PC is refused, so that no test runs against the wrong packages. Then:

```sh
pc-run --layer shop      # builds them from main; --from HEAD takes your branch
pc-run --refresh
```

If this one command does not need the new packages: `pc-run --old-deps -- <command>`.

`--layer` asks again only when your yes does not cover what is new: packages from another host, another kind of file, a changed `"layer"`, a commit that is not on main, or one older than the last. **Your yes does cover later versions and new packages from the same hosts.** Without a terminal it then ends with 78 and the command to run.

### Renewal by itself

`pc-run --renew` looks at main of each connected project and builds the packages anew when a lock file there changed. Try it once by hand, then let a timer of systemd do it every half an hour:

```sh
pc-run --renew
systemctl --user link ~/.local/libexec/pc-run/pc-run-renew.service
systemctl --user enable --now ~/.local/libexec/pc-run/pc-run-renew.timer
```

- It is off until you turn it on. `systemctl --user disable --now pc-run-renew.timer pc-run-renew.service` turns it off.
- It works in the clone where you last gave the yes or ran `--layer`, fetches only main there, and never asks. When it needs a yes, or the PC is off, the PC keeps the packages it has. `pc-run --status` says why; the next try comes after 30 minutes, later ones after 6 hours.
- Afterwards it runs `--refresh`, which also brings other changes of your settings into use.
- Branches with the old lock file are refused from then on, until they have main's: `--old-deps`, or merge main.
- Such a timer runs while you are logged in; `loginctl enable-linger` keeps it going. A key that only your desktop's ssh agent has is not there for it.
- It renews only projects with the recipes `npm`, `pnpm`, `pip` and `uv` as they come with `pc-run`, and none at all when an entry has `"base"`.

## A second project

The same again: `pc-run --connect` in its folder. Nothing is installed anew. The projects do not see each other's files or packages; they share the queue, the memory and the disk of the virtual machine.

A project without packages can join an entry that is there; its `keep`, `send` and `env` then hold for both. A project with packages always gets an entry of its own. When a repository stands in several entries, the first one counts, unless the project names another in a file `.pc-run.json` in its root: `{"environment": "shop"}`.

## Disconnect

```sh
pc-run --forget shop
```

It shows what would go: the entry, the files of the layer on Linux, and the layer on the PC. Then it asks. Other projects keep theirs.

- `pc-run --forget example/scripts` takes only that repository out of an entry that several share.
- If the virtual machine uses the layer just now, that file stays and `--forget` says so. Again after 4 idle minutes.
- What jobs left on the work disk goes when the virtual machine starts the next time; `pc-run --off` deletes it at once and cuts the jobs of **all** projects.
- It needs the PC. If the PC is off and you only want to stop the project: take its name out of `"repositories"` in `~/.config/pc-run/environments.json`. From then on it is refused.

To take off `pc-run` as a whole: [Undo](install.md#undo).

## By hand, without questions

`--connect` needs a terminal. Without one, for example when an agent runs it, it prints the same and writes nothing. The same steps with an editor:

1. **`pc-run --look`**: decide what has to stay. Its first line also has the name of the repository.
2. **Write the entry** into `~/.config/pc-run/environments.json`, after an example from above. From the moment it is there, a job can send files.
   - `"repositories"`: `owner/name` on GitHub, `gitlab.com/owner/name` or `git.example.org/owner/name` elsewhere.
   - `"keep"`: patterns for the whole path from the root. `*` also matches `/`, and capital letters do not count: `customers/*` is everything below that folder, `*.xlsx` every such file, `data.xlsx` only the one in the root.
   - `"send"`: patterns for committed files whose names look secret or like data and that are harmless, such as `*.env.example` or `fixtures/*.csv`; here capital letters count. An exact path, without `*`, also turns off the search for keys in that file, and is the only way for one that holds something or is a copy. Read the file first. `--connect` never writes this.
3. **`pc-run --look`** again: it now counts with the entry.
4. **`pc-run --layer shop`**, in the project, if it has packages. The first time it shows them and needs a yes at a terminal; with a recipe of your own it never asks. It sends them and main to the PC; `not in the layer:` names what stayed.
5. **`pc-run --refresh`**.

After a stricter `keep`, a layer that is on the PC still has the files from before. `--look` then says `ATTENTION`; steps 4 and 5 bring a new one.

## The network while packages are built

The container that puts packages together on Linux has no network, only a way out through `pc-run` (`door.py`). It lets through http and https to the public addresses of these hosts, and refuses all else by name: private addresses, every network that a card of the Linux machine is in, that machine itself, and in a cloud the addresses 169.254.169.254 and 168.63.129.16, which serve the machine's own keys and settings. Two things it does not recognise: public addresses that you reach through a VPN, and the outside address of your own router. With a recipe of your own, `"hosts"` closes these too.

- **For npm, pnpm, pip and uv** these are the hosts of your lock file and those that the recipe needs, such as nodejs.org. `--connect` and `--layer` show them before the yes.
- **For a recipe of your own** these are `"hosts"` in `layer`, or all public addresses without it.

Two settings in `~/.config/pc-run/config.json` open more. Both are off.

| You have | Setting |
| --- | --- |
| a registry or mirror in your local network | `"build_local": ["registry.example.com"]`, with a port when it is not 443: `"registry.example.com:4873"`. The host also has to be in the lock file, with https, or in `"hosts"` |
| a company's proxy as the only way to the internet | `"build_proxy": "http://proxy.example.com:3128"`. One with a password does not work. The proxy looks up the names then, so `pc-run` cannot see where they lead, and a recipe of your own needs `"hosts"` |

The image of the container is made once by `docker build`, with Docker's own network: it fetches Ubuntu and a few of its programs.

If a build says `the container could not use the socket`, Docker or SELinux forbids the way out. It then stops and never falls back to an open network: [Troubleshooting](troubleshooting.md#packages).
