<h1 align="center">Test Queue</h1>

<p align="center"><b>See which tests run on your Windows PC, and get the PC back with one button.</b></p>

<p align="center">
  <a href="https://github.com/pixelGQ/test-queue/actions/workflows/tray.yml"><img alt="build" src="https://github.com/pixelGQ/test-queue/actions/workflows/tray.yml/badge.svg?branch=main"></a>
  <a href="https://github.com/pixelGQ/test-queue/releases"><img alt="release" src="https://img.shields.io/github/v/release/pixelGQ/test-queue?color=0067C0"></a>
  <a href="LICENSE"><img alt="licence: MIT" src="https://img.shields.io/badge/licence-MIT-0067C0"></a>
</p>

<p align="center">English | <a href="README.ru.md">Русский</a></p>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/window-en-dark.png">
    <img src="docs/images/window-en-light.png" width="844" alt="Two windows of Test Queue. Left: three tests run, six wait in line, and a button says Pause for 1 hour. Right: the PC is yours until 6:19 PM, 48 minutes are left, and a button says Resume the tests.">
  </picture>
</p>

<p align="center"><sub>The program's own window with made-up jobs. Left: tests are running. Right: the PC is yours.</sub></p>

Scripts, a CI runner or coding agents run tests on your PC. You want to know what is going on there, and now and then you want the whole PC for yourself. Test Queue sits in the tray and does both: it shows what runs and what waits, and its button keeps new tests from starting until you are done.

## What you get

- **What runs and what waits.** Whose it is, how long it still takes, and what the next one waits for.
- **A pause button.** For half an hour, an hour, two, or until you resume. Running tests end normally, or you stop them now. Afterwards everything goes on by itself.
- **A timetable.** Pull its edge to the time when tests may go on.
- **A pause by itself while you play.** It begins and ends with a game from Steam. One switch turns it off.
- **Your day.** What passed and what failed, who waited how long, and why.
- **Small and quiet.** The installer has 1.5 MB, the program takes about 20 MB of memory while its window is closed. No administrator rights, and nothing is sent anywhere. English and Russian, light and dark as in Windows.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/timetable-en-dark.png">
    <img src="docs/images/timetable-en-light.png" width="844" alt="Two more windows. Left: the timetable, in which an edge is pulled to 6:01 PM. Right: the PC is yours while the game runs.">
  </picture>
</p>

## What it does not do

It starts no tests. It shows the jobs that others tell it about, and its pause is a small file. Whoever starts tests has to look at that file first. For your own scripts that is [one line](docs/pause.md). [pc-run](https://github.com/pixelGQ/pc-run), our tool that runs tests from a Linux machine on a Windows PC, does both from version 0.3 on.

## Start

1. **Install.** Download `test-queue-…-setup.exe` from the [latest release](https://github.com/pixelGQ/test-queue/releases/latest) and run it. It is not signed, so Windows asks once: *More info*, then *Run anyway*. You need Windows 11 on x64.
2. **Let it make a folder.** On the first start it offers to make a folder and a settings file. The settings page shows where they are.
3. **Show your tests.** Put [a small script](docs/status-files.md) in front of your command, and it appears in the window:

   ```sh
   export STATUS_FOLDER="$APPDATA/local.test-queue.tray/status"
   sh status.sh shop "All tests" npm test
   ```
4. **Turn on the pause.** Let your scripts wait for the PC and tell the program so: [how to](docs/pause.md). Until then it shows no pause button, because nobody would obey it.

Only want to look? `"%LOCALAPPDATA%\Test Queue\test-queue.exe" --demo` shows made-up jobs. Quit the running program first.

## Guides

| I want to | Read |
| --- | --- |
| show the jobs of my scripts | [Status files](docs/status-files.md) |
| make my scripts wait while the PC is mine | [The pause](docs/pause.md) |
| look up a setting, or remove the program | [Settings](docs/settings.md) |
| show a queue that several projects share | [Queue folder](docs/queue-folder.md) |
| show the jobs of a virtual machine or a service | [Greeting](docs/greeting.md) |
| know what it writes down about my tests | [History](docs/history.md) |
| know what it may do on my PC | [Security](SECURITY.md) |
| build it, or change something | [Contributing](CONTRIBUTING.md) |

## State: early

It has run every day since the end of December 2026, on one PC with Windows 11. Nobody else has tried it yet, and only AI agents have reviewed its code. Not tried: a second PC, Windows 10, Windows on ARM, a screen reader. If something is wrong, [tell us](https://github.com/pixelGQ/test-queue/issues/new/choose).

[MIT licence](LICENSE). Buttons, switches and menus are Microsoft's [Fluent web components](https://github.com/microsoft/fluentui), also under the MIT licence. This is no product of Microsoft or Valve.
