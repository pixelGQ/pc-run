# Settings, files and how to remove it

[Русский](ru/settings.md)

Everything stands in one file, `%APPDATA%\local.test-queue.tray\settings.json`. The program reads it again at every look, so a change counts within seconds. [settings.example.json](../settings.example.json) shows all of it.

## The file

| Key | Meaning |
| --- | --- |
| `language` | `auto` (that of Windows), `en` or `ru` |
| `sources` | where the jobs come from, up to 12: `kind`, `name` and what the kind needs |
| `projects` | `key` as in the jobs, `name`, `color` (`#rrggbb` or `ink`) and a `mark` made of shapes |
| `pause_file` | the file that the button writes; its folder must be there. See [the pause](pause.md) |
| `pause_readers_installed` | `true` once your scripts read that file; without it the program offers no pause at all |
| `pause_while_playing` | `true` unless you set `false`: a pause by itself while a game from Steam runs |

| Kind of source | Needs | What it is |
| --- | --- | --- |
| `status` | `folder` | one file per job, for any script: [status files](status-files.md) |
| `queue` | `folder` | a queue shared by several projects that keeps its state in file names: [queue folder](queue-folder.md) |
| `greeting` | `port`, `project` | a machine or service on 127.0.0.1 that tells its jobs: [greeting](greeting.md). When nobody answers it counts as switched off, which is nothing wrong |

Two more keys of a `greeting`: `memory_mb` says what the machine takes while it is on, unless its greeting says so itself. Leave it out when the machine also has a place in a `queue`, or it counts twice. `owners`, such as `{ "blog-": "blog" }`, gives jobs whose owner's name begins so to that project instead of `project`.

**What the settings page changes.** The language and the switch for games, each one value; the rest of your file stays as it is. While the file is missing or no JSON, a chosen language stands in `language.json` beside it.

**A mistake in the file.** A wrong value is left out and named on the settings page; the rest stays in use. If the file is no JSON at all, the program says so. A file that is read-only or held by another program is left alone.

## Where its files are

| Place | What |
| --- | --- |
| `%LOCALAPPDATA%\Test Queue` | the program |
| `%APPDATA%\local.test-queue.tray` | the settings, the folder for status files, what ends a pause |
| `%LOCALAPPDATA%\local.test-queue.tray` | the [history](history.md) of 30 days, and what the web view keeps |

It starts with Windows; the settings page has a switch for that. It makes no service, no task and no firewall rule.

## Install without questions

```bat
test-queue-0.5.1-setup.exe /S
```

## Remove

In Windows under *Installed apps*, or:

```bat
"%LOCALAPPDATA%\Test Queue\uninstall.exe" /S /DELETEAPPDATA
```

Without `/DELETEAPPDATA`, or without the tick in the window, the settings and the history stay for the next installation. Removing the program also ends a pause that it could have written.
