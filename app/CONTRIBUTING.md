# Contributing

Reports from other PCs help most now: what worked, what did not, on which Windows. [Open an issue](https://github.com/pixelGQ/test-queue/issues/new/choose), in English or Russian. A security problem goes [the private way](https://github.com/pixelGQ/test-queue/security/advisories/new).

## How it is made

| Folder | What it does |
| --- | --- |
| `engine/` | who is next and why, as pure functions with a [table of cases](engine/cases/queue-cases.json), and the history. No window, no system and no network; so far its answers are only noted beside what really happens |
| `core/` | sources, the watcher that asks the engine, the merged picture, pause file, settings. No window; its tests run on any system |
| `src-tauri/` | icon, window, autostart, installer. The page may call ten commands and nothing of [Tauri](https://tauri.app) |
| `ui/` | one page without a framework or a build step, all words in one file. Buttons, switches and menus are Microsoft's [Fluent web components](https://www.npmjs.com/package/@fluentui/web-components) 3.3.0, one unchanged file with its licence in `ui/fluent/`; `ui/theme.css` gives them the colours of Windows 11. The web view exists only while the window is open |

Texts from outside are data: cut, freed of control characters and only ever set as text. The program starts no other program and no shell.

## Build

**On Linux, with docker only:** `build/build.sh`. It tests the core and puts the installer into `dist/`. The versions are pinned in `build/Dockerfile`, `build/tools.sh`, `rust-toolchain.toml` and `Cargo.lock`. `CACHE`, `MEMORY` and `JOBS` say where the 3 GB of downloads go and how much of the computer it may take. The build fetches Microsoft's C runtime and Windows SDK with [cargo-xwin](https://github.com/rust-cross/cargo-xwin); by building you accept [their licence](https://go.microsoft.com/fwlink/?LinkId=2086102).

**On Windows:** `cargo tauri build` in `src-tauri`. `.github/workflows/tray.yml` does the same on GitHub's runner for every pull request.

**Without a network:** `build/offline/` is a recipe and an environment for [pc-run](https://github.com/pixelGQ/pc-run) that puts all tools and crates into one read-only layer. `build/offline/tray-fetch.sh Cargo.lock <folder>` downloads them, each pinned by its SHA-256; the jobs are `build/steps.sh checks` and `build/steps.sh installer "$PC_RUN_RESULTS"`.

## Tests

```sh
cargo test -p queue-engine -p queue-core   # any system
build/check-examples.sh                    # the scripts of docs/status-files.md and docs/pause.md; needs jq, and pwsh or docker
```

- `build/check-installer.ps1 <setup.exe>` installs and removes the program on a throwaway Windows.
- `electron build/pictures.cjs <scenes> <folder>` takes a picture of every state of the page in both languages and themes, under the program's own content policy, and fails when something runs out of the window. The scenes come from `cargo run -p queue-core --example scenes`, or from recorded answers of real sources (`--example recorded -- core/examples/recorded.json`).
- `electron build/readme-pictures.cjs <folder> docs/images` makes the pictures of the README from them.

## A change

- One thing in one pull request, with a test that fails without it.
- When behaviour changes, the guides change with it, in English and in Russian (`docs/ru`). If you do not write one of the two, say so and we do it.
- New words of the window go into `ui/texts.js`, in both languages.
- Whatever makes the program write, start or reach something new needs a word on why it is safe, and a line in [SECURITY.md](SECURITY.md).
- A line in [CHANGELOG.md](CHANGELOG.md).
