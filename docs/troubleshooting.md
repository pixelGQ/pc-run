# When something is wrong

[Русский](ru/troubleshooting.md)

**First: `pc-run --check`.** It goes through the installation and names the first thing that is missing, with the command that mends it. It only looks: all that it brings to the PC is its own script.

**Then read the line that begins with `pc-run:`.** It gives the reason, and mostly the way out.

- [Which exit code?](#which-exit-code)
- [The PC does not answer](#the-pc-does-not-answer)
- [The project is refused](#the-project-is-refused)
- [Packages](#packages)
- [The tests fail only on the PC](#the-tests-fail-only-on-the-pc)
- [Still stuck](#still-stuck)

## Which exit code?

| Code | It means | What helps |
| --- | --- | --- |
| 75 | no result from the PC: off, full, or not set up | the reason is printed. PC off or full: `pc-run --wait 20 -- …` |
| 76 | the command passed, but not all files came back | the message names the file |
| 78 | refused, nothing was sent | see [below](#the-project-is-refused) |
| 124 | out of time | `--minutes 40`, at most 60. The default is 15 |
| 137 | out of memory: a job gets 2300 MB | fewer workers, or a part of the tests |
| 141 | the reader of a pipe left early, as `head` does | put `set +o pipefail;` in front of the command when that is fine |
| anything else | your command ended with it | read its output |

## The PC does not answer

| Message | What to do |
| --- | --- |
| `the PC is off, asleep or not reachable` | Wake it. `ssh -o BatchMode=yes my-pc exit`, with your name for the PC, has to work without a question |
| `the PC began no script, over two connections` | ssh got through, but PowerShell did not start within 15 and then 45 seconds: the PC is very busy, or a profile of that account asks something. Log in once with `ssh my-pc` and look |
| `PowerShell began on the PC, but the script … did not arrive` | `scp` put the file somewhere else than into `.pc-run` of your account. The likely case is an OpenSSH before 9.0 on Linux together with a PowerShell profile on the PC that changes the folder: update OpenSSH, or take the `cd` out of the profile |
| `the PC did not answer in 90 s (setup); it goes on there by itself` | Wait a minute, then the same command again |
| `another command has been starting or changing the virtual machine on the PC for over 40 s` | Wait: the command itself tries again for 10 minutes. A step that hangs on the PC is ended by the next command once it is 15 minutes old |
| `the work disk that all jobs share was full while this command ran` | Run it again. If it comes again: `pc-run --off` when nobody needs the running jobs, the disk is new after that |
| `the PC is full: … GB of memory free, the guest needs 9` | Close something on the PC, or wait: `pc-run --wait 30 -- …` |
| `no free slot, place 3 of 5` | Others are first; it goes on by itself. `pc-run --status` shows who, and what the next one waits for |
| `the guest had no memory left for all its jobs, so this one starts again` | Nothing: it gets the room that it needed. If it ends with `three times`, run it when fewer jobs are there, or give the virtual machine more: [`memory_most_gb`](reference.md#configjson) |
| `another command is starting the guest, this one waits for the PC's answer` | Nothing. One command asks the PC, the others take its answer |
| `the PC could not say what it is doing, twice` | Windows is busy with its virtual machines. Try again in a minute; if it stays, restart the PC |
| `the owner uses the PC until 20:30` | Somebody paused the jobs [on the PC](tray.md). The command goes on by itself; whoever sits there can end the pause earlier |
| `the guest is not set up on the PC (pc-run --setup)` | `pc-run --setup` |
| `the base image … is not on the PC` | [Step 5](install.md#5-build-its-system-image) of the installation |
| `the guest did not get ready in 3 minutes` | `pc-run --off`, then again. After a new installation the image may be the reason: [step 5](install.md#5-build-its-system-image) |

## The project is refused

| Message | What to do |
| --- | --- |
| `no approved environment for this repository (example/shop)` | `pc-run --connect` in the project, at a terminal |
| the same with `it has no origin` | `git remote add origin https://github.com/OWNER/NAME.git`, with the address that the project has or will have. `pc-run` does not contact it |
| the same with `an alias of ~/.ssh/config` | An origin such as `git@work:example/shop.git` does not say which server that is. The message has two commands that put it right and keep your alias |
| the same with `not at an address of the form …` | `git remote -v`, then `git remote set-url origin …` to one of the forms in the message |
| `environments.json is not valid JSON: …` | Usually a comma too many or too few; the message has the line |
| `environments.json, shop: unknown key …` | A typing mistake; the message lists the known keys |
| `the guest does not know the environment shop yet` | `pc-run --refresh` |
| `the entry shop, its layer or pc-run itself changed after the last --refresh …` | The job runs, but with the old variables and packages. `pc-run --refresh` brings the new ones |

## Packages

| Message | What to do |
| --- | --- |
| `the packages on the PC are made from another package-lock.json` | Your branch has other packages. If this command does not need them: `--old-deps`. Else `pc-run --layer shop --from HEAD`, then `pc-run --refresh`; other branches are then refused |
| `the packages of shop are not on the PC yet` | `pc-run --layer shop`, then `pc-run --refresh`. If it says `but the guest does not know them yet`, only the second |
| `the layer was not built: the recipe failed (exit …)` | The end of its output follows; all of it is in `~/.cache/pc-run/layers/shop/build.log`. With `out of memory`: `PC_RUN_LAYER_MEMORY=2g pc-run --layer shop` |
| `the layer was not built: there is no recipe shop.sh in …` | `"recipe"` is missing in the entry, or your own file has not the name of the environment |
| `not NAME==VERSION with a sha256 hash: …` | Make `requirements.txt` with checksums, see [Python](connect-a-project.md#example-python) |
| `main has no package-lock.json. …` | `--from HEAD` when your last commit has it, else commit it. If it stays because it holds a token, take the token out |
| `this clone has no origin/main, origin/master or origin/HEAD` | `git fetch`, or `--from HEAD` with `--layer` |
| `Docker is not here …`, `mksquashfs 4.5 or later is not here` | Only projects with packages need them; the message has the command |
| `the packages of shop need a yes: …` | Something is new in them; the message says what. Run the command that it prints, at a terminal, read the list and type `yes` |
| `nothing can be installed from the lock files as they are. … has no sum` | The lock file has no checksum for that package. Make it anew with a current npm, pnpm or uv. A package from git or from an address without https never has one: [a recipe of your own](connect-a-project.md#a-recipe-of-your-own) |
| `the lock file of shop cannot be read here` | `sudo apt-get install python3-yaml` for pnpm; for uv with a Python before 3.11 `sudo apt-get install python3-tomli` |
| `closed for builds: registry.example.com (…)` at the end of a failed build | The build wanted to reach a place that is not open to it. In your local network: [`build_local`](connect-a-project.md#the-network-while-packages-are-built). A host that a recipe of your own needs: `"hosts"`. Any other that you do not know: do not open it, look which package wants it |
| `the container could not use the socket in …` | The only way out of a build is a socket that the container has to open. SELinux (Fedora, RHEL) or a Docker that runs on another machine or in another file system forbids it, or your own `Dockerfile` has no python3. We have tried it with Docker Engine on Ubuntu only |

## The tests fail only on the PC

| What you see | Why, and what to do |
| --- | --- |
| `ENOTFOUND`, `EAI_AGAIN`, `Could not resolve host` | The command wants the internet, and there is none. Packages belong into the layer; tests that call a server cannot run there |
| a file is missing, or tests are skipped | It stayed on Linux. The first lines of the job name it: `not sent, git does not know it: sample.json` needs `git add -N sample.json` |
| `… (looks secret)` or `… (may hold data)` for a harmless committed file, such as a table for a test | Read it, then write a pattern for its name, such as `fixtures/*.csv`, into `"send"` of the entry, by hand |
| `… (holds …)` or `… (the same as …)` for a harmless committed file | The same with its exact path. Nobody then searches that file for keys |
| `command not found` | The virtual machine has little installed: bash, git, Python 3.12, Node 24. Is the folder of the program in `PATH` of the entry, and did you `--refresh`? Else [a recipe of your own](connect-a-project.md#a-recipe-of-your-own) |
| a commit id or an old commit is not there | The job sees one commit on top of main, not your whole history |
| slower than expected | `--verbose` prints the time of each step, `--status` who else runs. `processors short for 12 s` in the last line: other jobs or programs of the PC had them. More processors: [Reference](reference.md#configjson) |

## Still stuck

[Open an issue](https://github.com/pixelGQ/pc-run/issues/new/choose) with the output of `pc-run --check` and the lines that begin with `pc-run:`. Leave out names and addresses that you do not want to publish. For a security problem use [the private way](https://github.com/pixelGQ/pc-run/security/advisories/new).
