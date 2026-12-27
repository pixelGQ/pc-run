# Contributing

Reports from other PCs help most now: what worked, what did not, on which Windows. [Open an issue](https://github.com/pixelGQ/pc-run/issues/new/choose). A security problem goes [the private way](https://github.com/pixelGQ/pc-run/security/advisories/new).

## The files

| File | What it does | Where it runs |
| --- | --- | --- |
| `pc-run` | the command: decides what goes, sends it, shows the output | Linux |
| `layer.py`, `layers/` | put the packages of a project together | Linux, in Docker |
| `seed_iso.py` | writes the boot CD of the virtual machine | Linux |
| `install.sh`, `release.py` | install; make a clean folder for a release | Linux |
| `host.ps1` | makes, starts and removes the virtual machine | Windows |
| `relay.cs` | passes data from ssh to the virtual machine | Windows |
| `agent.py`, `launch.sh` | run the jobs, each in a sandbox | the virtual machine |
| `image/` | builds the system image | Windows, once |
| `app/` | Test Queue, the program in the tray, with [a page of its own](app/CONTRIBUTING.md) | Windows |

Apart from `app/` there are no packages to install: the standard library of Python, bash and Windows PowerShell 5.1.

## Tests

```sh
python3 -IB test_pc_run.py
python3 -IB test_seed_iso.py          # needs libarchive
python3 -IB image/test_image.py       # its PowerShell part needs pwsh
```

On Windows: `powershell -File test_host.ps1`. None of them needs Hyper-V; GitHub runs them for every pull request. What they do not cover is the start of the virtual machine and the relay at work. If you change `host.ps1`, `relay.cs`, `agent.py` or `launch.sh`, say in the pull request whether you ran it on a PC.

## A change

- One thing in one pull request, with a test that fails without it.
- Whatever makes more files travel, opens the sandbox or gives the PC something new to keep needs a word on why it is safe, and a line in [SECURITY.md](SECURITY.md).
- When behaviour changes, the guides change with it, in English and in Russian (`docs/ru`). If you do not write one of the two, say so and we do it.
- A line in [CHANGELOG.md](CHANGELOG.md).

## A release

`release.py` copies the files of one commit into a new repository with a single commit and no remote, and makes nothing when it finds a name from your list, a key or a token. `./release.py` without arguments prints how to call it.
