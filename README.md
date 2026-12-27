<h1 align="center">pc-run</h1>

<p align="center"><b>Run your project's tests on your own Windows PC, from your Linux machine.</b></p>

<p align="center">
  <a href="https://github.com/pixelGQ/pc-run/actions/workflows/test.yml"><img alt="test" src="https://github.com/pixelGQ/pc-run/actions/workflows/test.yml/badge.svg?branch=main"></a>
  <a href="https://github.com/pixelGQ/pc-run/releases"><img alt="release" src="https://img.shields.io/github/v/release/pixelGQ/pc-run?color=2457D6"></a>
  <a href="LICENSE"><img alt="licence: MIT" src="https://img.shields.io/badge/licence-MIT-2457D6"></a>
</p>

<p align="center">English | <a href="README.ru.md">Русский</a></p>

<p align="center"><img src="docs/images/terminal.svg" width="880" alt="A terminal: pc-run -- npm test wakes the virtual machine on the PC, shows the output of the tests and ends with exit 0"></p>

<p align="center"><sub>Output of a real run, shortened. It took 16 seconds, most of them to start the virtual machine. While that runs, a job begins in under a second.</sub></p>

Your code lives on a small Linux server or laptop, and its tests are slow there. At home stands a Windows PC that is idle most of the day. Put `pc-run --` in front of the command, and it runs on the PC:

```sh
pc-run -- npm test
```

The output appears in your terminal and the exit code is that of your tests, as if they had run where you are. You need not commit or push first.

## What you get

- **Your work as it is.** Uncommitted changes and new source files go along.
- **Files that look secret stay.** `.env`, keys, known kinds of tokens and everything that git ignores are not sent. You see the list before the first job; look at it, for a program cannot know every secret.
- **Tests cannot reach your network.** They run in a virtual machine that has no network card.
- **The PC stays yours.** The virtual machine starts when there is work and turns itself off after 4 idle minutes. A button at the PC can [pause all jobs](docs/tray.md). No service is installed, nothing starts with Windows, and [a few steps](docs/install.md#undo) take it off again.
- **Several jobs at a time.** About four side by side with the default settings, up to 8 with more processors; the rest waits in a queue where projects take turns. Handy when coding agents work in parallel.

## See it on the PC

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="app/docs/images/window-en-dark.png">
    <img src="app/docs/images/window-en-light.png" width="760" alt="Two windows of Test Queue. Left: three tests run, six wait in line, and a button says Pause for 1 hour. Right: the PC is yours until 6:19 PM, and a button says Resume the tests.">
  </picture>
</p>

**[Test Queue](app/README.md)** is a small program for the tray of a Windows PC. It shows which tests run and what waits, and one button gives the PC back to you: for an hour, until you resume, or by itself while a game from Steam runs. The tests wait and go on afterwards. [Download it](https://github.com/pixelGQ/pc-run/releases/latest).

It also works without `pc-run`, with [any script](app/docs/status-files.md) that runs tests on the PC. `pc-run` itself will show its jobs there and obey the pause from version 0.3 on, which comes next.

## How it works

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/how-it-works-en-dark.svg">
    <img src="docs/images/how-it-works-en-light.svg" width="960" alt="You type pc-run -- npm test on Linux. Only the files that may go are sent to the PC. A virtual machine without a network runs the command there. The output and the exit code come back.">
  </picture>
</p>

1. **You type the command** in your project, on Linux.
2. **The files go to the PC** over ssh. What looks secret stays, and `pc-run` names it.
3. **The command runs** in a virtual machine without a network, in a copy of your project of its own.
4. **The output and the exit code come back.** The copy is deleted.

The virtual machine is offline, so `npm install` would fail there. Instead `pc-run` puts your packages together once on Linux, in a Docker container, and lays them on the PC as a read-only disk. That happens again only when your lock file changes.

## Is it for you?

| Yes, when | No, when |
| --- | --- |
| you work on Linux and own a Windows PC (x86-64) with Hyper-V, so not Windows Home | the tests need the internet, a database elsewhere, Docker or a graphics card |
| your tests run on Ubuntu 24.04 | they need Windows or macOS |
| one command gets by with 2300 MB of memory and 60 minutes | several people without access to your PC should use it |

## Start

You need:

- **on Linux:** Python 3.9 or later, git, ssh; Docker only for projects with packages;
- **on the PC:** Hyper-V, an OpenSSH server, 9 GB of free memory and 80 GB of free disk.

Plan half an hour. The steps in short; the [installation guide](docs/install.md) explains each one, and `pc-run --check` says at any time what is still missing:

```sh
git clone https://github.com/pixelGQ/pc-run.git && cd pc-run
./install.sh                 # 1. the program, for your account only
                             # 2. the ssh name of your PC into ~/.config/pc-run/config.json
pc-run --setup               # 3. the virtual machine on the PC
                             # 4. its system image: one script on the PC, see the guide
cd ~/my-project
pc-run --connect             # 5. shows which files would go, and asks
pc-run -- npm test           # 6. your tests, on the PC
```

## Guides

| I want to | Read |
| --- | --- |
| install it, or take it off again | [Install](docs/install.md) |
| run the tests of my project on the PC | [Connect a project](docs/connect-a-project.md) |
| use it in an npm script, a git hook, CI or with coding agents | [Use it in your checks](docs/in-your-checks.md) |
| see the jobs in the tray of the PC, and pause them there | [See your jobs in the tray](docs/tray.md) |
| see the tests on the PC, and pause them there | [Test Queue](app/README.md) |
| understand a message or an error | [When something is wrong](docs/troubleshooting.md) |
| look up an option, a setting or an exit code | [Reference](docs/reference.md) |
| know what stays at home, and what an attacker could do | [Security](SECURITY.md) |
| know what has been tried and what has not | [State](docs/state.md) |

## State: early

Version 0.1 has run from the first step to the last on one real PC, once. Its security was reviewed only by AI agents, by no person. [State](docs/state.md) says exactly what was tried. If something fails for you, [tell us](https://github.com/pixelGQ/pc-run/issues/new/choose); `pc-run --check` and the last lines of the output help most.

## Contributing

[CONTRIBUTING.md](CONTRIBUTING.md) says how to run the tests and what a change needs. Found a hole? [Report it privately](https://github.com/pixelGQ/pc-run/security/advisories/new).

[MIT licence](LICENSE)
