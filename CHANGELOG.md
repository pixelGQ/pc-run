# Changelog

Versions follow [Semantic Versioning](https://semver.org). Before 1.0 a minor version may change settings; it is then said here, with what to do.

## 0.1.1 - 2026-12-26

Security repairs, and others for commands that hung and builds that broke off. Update: `git pull`, `./install.sh`, then `pc-run --setup` and `pc-run --refresh`. The system image and your settings stay.

**Security**

- `--look` and `--connect` could start a program that a repository names in its own git configuration, before you approved that repository. They start none now. This matters for folders that came with a `.git` of somebody else, such as an unpacked archive.
- What the search for keys and tokens had found in a file was remembered for all projects without a check that git had handed out the right content. A manipulated repository could make `pc-run` take a file with a key of another project for harmless, and send it to the PC. The content is compared now, a damaged repository is refused, and what 0.1.0 remembered is not used any more.
- A file made for it could keep that search busy for hours, or use up the memory. An ordinary UTF-16 file of 60 MB did that too.
- A pnpm project whose entry names the folder `patches` could run a program of its own while its packages are put together: a lock file inside that folder counted, and the `.pnpmfile.cjs` beside it ran, against what `SECURITY.md` says. Now only lock files and lists count that the entry names one by one, and pnpm runs no pnpmfile unless the entry names one itself; then also those that `pnpm-workspace.yaml` names. Of a folder the recipes `npm`, `pnpm`, `pip` and `uv` get only its `.patch` and `.diff` files. If your entry names a folder for anything else, such as the `package.json` files of a workspace, name the files; `pc-run --layer` says how many it left out. A recipe of your own still gets the whole folder; if you made it from one of ours, take over the new lines.
- More logins for package registries are found and stay on your machine: `_authToken` and `npmAuthToken` with a colon, as in `pnpm-workspace.yaml` and `.yarnrc.yml`, `npmAuthIdent`, and `?token=` in the address of a package, as npm, pnpm, yarn 1 and uv write it into their lock files and as pip takes it after `--index-url`. A file that went before with one in it now stays; `pc-run` names it.

**Repairs**

- A command could wait for ever for the PC. Windows' ssh now and then never passes on that the input has ended; a PowerShell then hung on the PC for good, and enough of them used up the shared connection. Nothing goes through that input any more: `pc-run` brings its script as a file into `.pc-run` in the profile of your account on the PC, and runs it only when its SHA-256 is right. One that has not begun after 15 seconds is tried again over a connection of its own, for up to 45.
- What hangs on the PC is ended when `pc-run` gives up or is stopped. A step that must not stop in the middle, such as `--setup`, goes on there by itself instead; if it hangs, the next command ends it once it is 15 minutes old. The start of the virtual machine may take 150 seconds there now, not 90.
- A command that had a place in the queue keeps trying for 20 minutes when the virtual machine goes away, also without `--wait`, and keeps its age. `--wait 0` gives the quick exit 75 back.
- A small program that is built on the PC gets its name only when it is whole, so a start that breaks off leaves no half one.
- Packages could fail to build by chance, when Docker counted their size while a file went away. It is asked again now.
- A copy to the PC that fails at once is tried a second time, over a connection of its own.
- `--look` and `--connect` also name the files that belong to an open database, such as `app.db-wal`.

PowerShell processes that 0.1.0 left hanging on the PC are not found by this version: restart the PC once, or end those that have `findstr.exe '^'` in their command line.

## 0.1.0 - 2026-12-24

The first public version.

- `pc-run -- <command>` runs a command of your git worktree in a virtual machine without a network on your Windows PC, with your uncommitted changes, and ends with its exit code.
- `--look` shows what would go to the PC, `--connect` lets a project go after a yes at the terminal, `--forget` takes it away again.
- Packages from npm, pnpm, pip and uv, or by a recipe of your own.
- `--pictures` and `--get` bring files back.
- A queue for several projects and agents: `--status`, `--wait`, `--urgent`, `--pause`, `--off`.
- `--check` names the first thing that is missing and the command that mends it.
- A script that builds the system image on the PC.
- Guides in English and Russian.

It has run whole on one real PC, once. [What has been tried and what has not](docs/state.md).
