# Test Queue

A small program in the Windows 11 tray. It shows which tests run and wait on this PC, whose they are and how much of the PC they
take, and it frees the PC for a while: with a button, on a timetable whose edge can be pulled, from the menu of its icon, and by itself
while a game from Steam runs. It says of each waiting job what it waits for, sums up the day, and keeps a
[history](docs/history.md) of who waited how long and why. It is only a viewer and a switch: tests run the same
without it. It needs no administrator rights and sends nothing anywhere.

## Connect your tests

The first start offers to make a folder. Any script that writes one small file per job into it shows up in the program;
[docs/status-files.md](docs/status-files.md) has the format and two scripts to copy.

Everything else stands in the settings file, `%APPDATA%\local.test-queue.tray\settings.json`, which is read again at
every look; [settings.example.json](settings.example.json) shows all of it.

| Key | Meaning |
| --- | --- |
| `language` | `auto` (that of Windows), `en` or `ru`; the settings view changes this one value and leaves the rest of the file as it is |
| `sources` | where the jobs come from, up to 12: `kind`, `name` and what the kind needs |
| `projects` | `key` as in the jobs, `name`, `color` (`#rrggbb` or `ink`) and a `mark` made of shapes |
| `pause_file` | the file that the button writes; its folder must be there |
| `pause_readers_installed` | `true` once those who start tests read that file; without it the program offers no pause at all |
| `pause_while_playing` | `true` unless set: a pause while a game from Steam runs; the settings view has a switch for it |

| Kind of source | Needs | What it is |
| --- | --- | --- |
| `status` | `folder` | one file per job, for any script |
| `queue` | `folder` | a queue shared by several projects that keeps its state in file names, see [docs/queue-folder.md](docs/queue-folder.md) |
| `greeting` | `port`, `project` | a test machine on 127.0.0.1 that greets a connection with its jobs, see [docs/greeting.md](docs/greeting.md). When nobody answers it counts as switched off, which is nothing wrong |

Two more keys of a `greeting`: `memory_mb`, what the machine takes while it is on, unless its greeting says so itself
(leave it out when the machine also has a place in a `queue`, or it counts twice), and `owners`, such as
`{ "blog-": "blog" }`: jobs whose owner's name begins so belong to that project instead of `project`.

A wrong value is left out and named in the settings view; the rest stays in use. While the file is missing or no
JSON, a language chosen in the settings view stands in `language.json` beside it; as soon as the settings file is right, it counts. A settings
file that is read-only or held by another program is left alone, and the view says that everything stays as it was.

## The pause file

```json
{"protocol":1,"since":"2026-01-31T10:00:00Z","until":"2026-01-31T11:00:00Z","stop":false}
```

While it is valid, start no test. Running ones end normally with `stop` as `false`; with `true` they are stopped at once. That is
what "Stop them now" writes, a button that is there while the last ones end, so look at the file again as long as tests run. A time that has
passed or a file that cannot be read is no pause. This program always writes an end, 1 minute to 12 hours away; a reader should also let a
file with `until` as `null` or a later end count for no more than 12 hours after `since`, and take one without `stop` as `false`.
The program writes the file whole and moves it into place, and removes it when the PC is given back.

"Until I go on" is written as 12 hours. A game is written as 30 minutes, anew every five while it runs, with the same `since`: should the
program be killed, the tests go on by themselves. What really ends a pause stands only in the program's own `pause-ends.json` beside the
settings.

A game is what Steam says it runs: the program reads two numbers of Steam in the registry every few seconds and changes nothing there. That
includes tools started from Steam. The pause ends with the game, with this program, or after 12 hours of play. One that you set yourself stays
as you set it; should it run out during a game, that of the game follows. When you let the tests go on during a game, they do until the next one.

## Install and remove

Run the installer; it is for the current user only and not signed, so SmartScreen asks once (More info, Run anyway).
Silently: `"Test Queue_0.5.1_x64-setup.exe" /S`. To remove everything, the settings included:

```bat
"%LOCALAPPDATA%\Test Queue\uninstall.exe" /S /DELETEAPPDATA
```

Without `/DELETEAPPDATA`, or without the tick in the window, the settings and the history stay for the next installation.
Removing the program also ends a pause it could have written.

## Look at it without tests

`test-queue.exe --demo` shows made-up jobs and reads and writes nothing; the menu of the icon has all states.
Quit a running Test Queue first, because only one runs at a time.

## Build

On Linux, with docker only: `build/build.sh`. It tests the core and puts the installer into `dist/`. The versions are
pinned in `build/Dockerfile`, `build/tools.sh`, `rust-toolchain.toml` and `Cargo.lock`. `CACHE`, `MEMORY` and `JOBS`
say where the 3 GB of downloads go and how much of the computer it may take. The build fetches Microsoft's C runtime and Windows SDK with
[cargo-xwin](https://github.com/rust-cross/cargo-xwin); by building you accept
[their licence](https://go.microsoft.com/fwlink/?LinkId=2086102).

Without a network: `build/offline/` is a recipe and an environment for pc-run that puts all tools and crates
into one read-only layer. `build/offline/tray-fetch.sh Cargo.lock <folder>` downloads them, each pinned by its SHA-256;
the jobs are `build/steps.sh checks` and `build/steps.sh installer "$PC_RUN_RESULTS"`.

On Windows: `cargo tauri build` in `src-tauri`; `.github/workflows/tray.yml` does it on GitHub's runner.

`electron build/pictures.cjs <scenes> <folder>` takes a picture of every state of the page in both languages and themes, under the program's
own content policy, and fails when something runs out of the window. The scenes come from `cargo run -p queue-core --example scenes`, or from
recorded answers of real sources (`--example recorded -- core/examples/recorded.json`). `build/check-examples.sh` runs the scripts of the page about
status files, `build/check-installer.ps1` installs and removes the program on a throwaway Windows.

## How it is made

- `engine/`: who is next and why, as pure functions with a [table of cases](engine/cases/queue-cases.json), and the history.
  No window, no system and no network; so far its answers are only noted beside what really happens.
- `core/`: sources, the watcher that asks the engine, the merged picture, pause file, settings. No window; its tests run on any system.
- `src-tauri/`: icon, flyout, autostart, installer. The page may call ten commands and nothing of Tauri.
- `ui/`: one page without a framework or a build step, all words in one file. Buttons, switches and menus are Microsoft's
  [Fluent web components](https://www.npmjs.com/package/@fluentui/web-components) 3.3.0, one unchanged file with its licence in `ui/fluent/`;
  `ui/theme.css` gives them the colours of Windows 11. The web view exists only while the flyout is open.

Texts from outside are data: cut, freed of control characters and only ever set as text. The program starts no other
program and no shell.
