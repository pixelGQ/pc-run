# Changelog

Versions follow [Semantic Versioning](https://semver.org). Before 1.0 a minor version may change settings; it is then said here, with what to do.

## 0.3.4 - 2026-12-29

Update: `git pull`, `./install.sh`, then `pc-run --refresh`. Your settings and the packages on the PC stay.

- **Every command starts sooner.** Before each command the guest read all files of the repository again to see which ones you changed. For 13,000 files that took 1.4 seconds and as much processor time, for a command of half a second too. Now git keeps what it knows of the files and reads only the changed ones: 0.1 seconds.

## 0.3.3 - 2026-12-29

Update: `git pull`, `./install.sh`, then `pc-run --refresh`. Your settings and the packages on the PC stay.

- **`--minutes 1` gets a quick place at once.** The queue knew a command as short only when it had run before. So a new one that takes half a second, such as a formatter for the files you just changed, waited like a long test, on a full PC of ours up to 15 minutes. Now you say that a minute is enough, and it starts beside the long ones. After that minute it is stopped with exit code 124.

## 0.3.2 - 2026-12-29

Update: `git pull`, `./install.sh`, then `pc-run --refresh`. Your settings and the packages on the PC stay.

- **The queue is shared by chats, not by worktrees.** An agent that works in three worktrees held five of our seven places, while the check that a merge waited for stood tenth. Now a chat gets two long places and two short ones while another chat waits, however many worktrees it and its helpers have. Of 620 jobs of one morning, played again by the new rules, the chat that waited longest would have waited 91 seconds instead of 168 on average, and all jobs together 34 instead of 38. [What counts as a chat](docs/reference.md#the-queue).
- **Two `--first` per chat** instead of one per clone, so the checks of two merges need not wait for each other. `--urgent` stays at one per clone.
- A job that has waited long and lacks memory is no longer passed by one short job after the other when those run on for longer than promised, also when it lacks processors too.
- A long job that its own chat holds back no longer takes the turn of the others.

## 0.3.1 - 2026-12-28

Update: `git pull`, `./install.sh`, then `pc-run --refresh`. Your settings and the packages on the PC stay.

- **Running jobs share the processors equally**, however many threads each has, and stay on as many processors as they may use together. Beside a job with eight busy threads a job with one took 2.7 times as long as alone, when the PC left them 3 of 12 processors. Now it takes 1.25 times as long, and the busy one gets no less done.

## Test Queue 0.5.2 - 2026-12-28

- **The seconds go evenly.** Every two seconds the program's answer set the clock of the window back by a part of a second, so a time stood still and then jumped by two. The window now reads the clock of the PC itself.
- **The digits of a time roll** when they change, and the bars of running tests move without steps. Both stay still when *Animation effects* are off in Windows.
- The line of a running test is no longer made anew when something else in the window changes.

## 0.3.0 - 2026-12-28

Update: `git pull`, `./install.sh`, then `pc-run --setup` and `pc-run --refresh`. The system image, your settings and the packages on the PC stay.

**What to do.**

- **Your next `pc-run --layer NAME` asks once**, at a terminal, as there is no yes for your packages yet. A script that runs it without a terminal gets 78 until then.
- A project whose lock file has packages without a checksum, from git or without https keeps the packages it has, but gets no new ones from our recipes: [a recipe of your own](docs/connect-a-project.md#a-recipe-of-your-own) still can.
- An entry that names a lock file only in `"reads"` has to name it in `"inputs"`.
- A registry in your local network, or a company's proxy, now needs [a setting](docs/connect-a-project.md#the-network-while-packages-are-built).
- For pnpm the Linux machine needs `python3-yaml`, for uv Python 3.11 or `python3-tomli`. `pc-run --check` says so.

**The PC**

- **The owner of the PC can pause the jobs there**, with the button of [Test Queue](app/README.md) or any program that writes its small file. No job starts then, running ones end or are stopped at once and begin again later, and the virtual machine gives its memory back. `pc-run` looks for the file without any setting; `"pause_file"` names another place, or `""` turns it off.
- **The jobs in the tray:** with `"tray_port"`, off by default, the PC tells there which jobs run and wait. Every program on the PC can read that list. [Settings for both sides, and who sees what](docs/tray.md).
- Values in a command that look secret are left out where the queue shows it.

**Packages**

- **A build has no network any more, only a way out to agreed hosts:** those of your lock file and of the recipe, over http and https. Before, it reached your local network and the machine itself. [What it does not recognise](SECURITY.md). The rules for a firewall are gone from the guide.
- **`--connect` shows the packages before the yes:** how many, by which program, from which hosts. One yes then writes the entry, builds the packages and sends them.
- **A lock file needs a checksum for each package.** One without, or a package from git or without https, is refused with its name.
- **`pc-run --renew`** builds packages anew when a lock file changed on main. A timer for it comes along, off until you turn it on.
- New settings: `"build_local"` and `"build_proxy"` in `config.json`, `"hosts"` in the `"layer"` of an entry for a recipe of your own.

**The queue**

- **The queue is fair:** projects take turns, and the one that used least of the PC in the last hour goes next. A job that has waited 10 minutes gets every second start.
- **Jobs with many files use far less of the processor.** Creating a file cost more the more files had just been deleted, on a busy PC 2 to 3 milliseconds each. Now it is always the same small amount.
- **More jobs side by side.** What runs counts as what it really uses, not as two processors each, and a short pause of the PC's own programs no longer changes the number of jobs.
- **`--first WHY`** for the check that a merge or a release waits for. `--urgent` no longer waits for a free processor.
- `--status` says what the next job waits for, and why the virtual machine did not start. The last line of a job says how long it stood still for want of a processor, and `PC_RUN_CPU_PRESSURE` tells the job itself.
- **A full virtual machine no longer stands still:** one job begins again with the room that it needed. When a job runs twice, a line in its output separates the runs.
- One command starts the virtual machine for all that wait for it. Before, each of them asked the PC, and each sent the boot CD.
- The same test sent with slightly other words, another number of lines or redirection, is recognised, so that its time and memory are known.
- A `pc-run` that is stopped while it sends its files no longer keeps the virtual machine on for ever; a long packing no longer looks like that.
- A SIGTERM ends `pc-run` also in the moments when Python would have ignored it.

## Test Queue 0.5.1 - 2026-12-27

The first public version of [Test Queue](app/README.md), the program for the tray of the PC, in the folder `app/`. `pc-run` itself is the one of 0.2.0.

- **What runs and what waits** on the PC, whose it is, how long it still takes, and why the next one waits. In the look of Windows 11, light and dark, in English and Russian.
- **The pause:** for 30 minutes, one or two hours, or until you resume; also from the menu of the icon. Running tests end normally, or "Stop them now" stops them.
- **The timetable:** who had the PC, who comes next, and an edge that you pull to the end of your pause.
- **A pause by itself** while a game from Steam runs. The settings page has a switch for it.
- **Guides** with scripts to copy, for the jobs of [any script](app/docs/status-files.md) and for [the pause](app/docs/pause.md).

## 0.2.0 - 2026-12-26

More names stay on your machine. Update: `git pull`, `./install.sh`, then `pc-run --setup` and `pc-run --refresh`. The system image stays.

- **Files that may hold people's data stay**, also when they are committed: `*.csv`, `*.db` with what belongs to it (`*.db-wal`), `*.sqlite*`, `*.dump`, `*.wav`, `*.mp3`, `*.m4a`, each also packed with gz, bz2, xz or zst. They are listed as `(may hold data)`.
- **SQL is source and goes, but not a dump:** it stays when it is packed, when its name has `dump`, `backup`, `export` or `snapshot` at its start or end, or when it holds rows, as `COPY ... FROM stdin` with a row after it or 100 and more inserted ones. A dump of the tables alone goes, unless its name says dump.
- `token.json`, in small letters, `cookies*.txt` and `*cookies.txt` stay as `(looks secret)`.
- **Capital letters no longer count in `keep`:** `*.txt` also holds back `NOTES.TXT`. In `send` they still count.
- `--look` and `--connect` name more recordings: `*.ogg`, `*.opus`, `*.flac`, `*.aac`, `*.webm`, `*.mp4`. These go.
- **The work disk that all jobs share has 32 GB** from the next `--refresh` on, or 12 as before when under 100 GB are free on the PC. A command that fails while it is full ends with 75 and says so, and one that fills its own 6 GB is told that. A job's disk holds twice as many files.
- When more than eight files stay, the line before a job says how many, and how many of them because they may hold data.

**What to do.** When your tests need such a committed file, read it and write a pattern for its name into `"send"` of the entry, for example `"send": ["fixtures/*.csv"]`; a file with rows needs its exact path. `pc-run --look --verbose` shows what stays before you start a job. Entries with `"trust_main": true` send these files as before. If a job says that a layer or the boot CD is older than the rules: `pc-run --layer NAME`, then `pc-run --refresh`.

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
