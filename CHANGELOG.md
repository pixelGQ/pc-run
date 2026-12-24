# Changelog

Versions follow [Semantic Versioning](https://semver.org). Before 1.0 a minor version may change settings; it is then said here, with what to do.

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
