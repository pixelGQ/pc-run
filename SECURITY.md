# Security

`pc-run` sends your worktree to another computer and runs commands there that an agent or a package may have written. This page says what could go wrong, what stops it, and where the gaps are. "The guest" is the virtual machine on the PC. Test Queue, the program in the tray, has [its own page](app/SECURITY.md).

- [Report a hole](#report-a-hole)
- [Threats and defences](#threats-and-defences)
- [What goes](#what-goes), [what stays on your machine](#what-stays-on-your-machine), [who approves](#who-approves)
- [Known gaps](#known-gaps)

**State:** early. It has run whole on one real PC, once; the client has changed since ([State](docs/state.md)). AI agents have reviewed its security, and what they found is repaired or stands under [Known gaps](#known-gaps); no person has reviewed it.

## Report a hole

[Report it privately](https://github.com/pixelGQ/pc-run/security/advisories/new), or with "Report a vulnerability" on the repository's Security tab. Please do not open a public issue for it, and never put a real key or token in a report.

## Threats and defences

A job may run code written by an agent or by a package, so treat it as hostile.

| A job could try to | What stops it |
| --- | --- |
| reach the PC, your network or the Linux machine | The VM has no network card, no serial pipe and only its own disks; checked at each start of the guest. A job also has its own empty network namespace. The Hyper-V socket to the PC is closed to it, and so are 32-bit system calls and `io_uring` |
| change the tools, or what the next job sees | Image, prepared checkout and layers are read-only; each job writes to its own copy, deleted afterwards. Own process, IPC and mount namespaces, no capabilities, no new privileges |
| read another project's files or commands | Each project has its own object store and sees only its environment's layer. The commands and variables of other jobs are hidden, each job has its own terminals, `/run` is read-only and the kernel's keyring is closed. Worktrees of one project share a store |
| become root in the guest | No program of root starts when a job crashes, and the sockets of root's services are closed. The guest is offline and is wiped at the next start. But such a job can read and change every job of that boot, results included. Between it and the PC is Hyper-V |
| use up the PC | Fixed number of processors (lowest weight), memory within the limits you set, a work disk of 32 GB (12 when under 20 GB more than `disk_free_gb` are free). Per job: 2300 MB of memory, 3000 processes, 6 GB of disk, the time limit. Six jobs that fill their 6 GB, or two with the small one, fill the work disk together; then a job that fails ends with 75 and the reason instead of a red result |
| take your secrets | Ignored new files never go, also when a branch changes `.gitignore`: what main ignores, today or where the branch left it, and what your own ignore list names, stays until you make git know the file (`git add -N`). A file with a git filter (git-crypt, LFS) that is not set up in the repository's own configuration stays, once it differs from the index. Names such as `.env*`, keys, credential files, tables, databases and recordings stay, committed or not, and so does a copy of one under any other name. File contents are searched for private keys and tokens, also in UTF-16, and so are the names of files and folders. New files that are no source stay until git knows them. Three states of the project are sent: your files as they are, your last commit, and the merge base with main. So a file that your branch deleted still goes, because main had it. No other commit is sent with a job; `--layer` sends all files of `origin/main` or of the commit after `--from`, and `--refresh` those of `origin/main` for an environment with `base`, by the same rules, and both say so. [Below](#what-stays-on-your-machine) are the exact rules and their gaps |
| attack the Linux machine with its results | Only plain files under requested names, never executable, never `.git` or `HEAD` (no hidden repository), links not followed. Nothing of `--get` replaces a file that the job did not get, or that changed here meanwhile; only below a path that git ignores itself, on main too, such as `dist`, are ignored files replaced, but none whose name looks secret. At most 2000 files and 128 MB |
| attack your terminal with its output | Control characters and signs that turn the direction of text become a `?`, also in the messages of `pc-run`. Colours stay on a terminal. In a job's output the carriage return stays, for progress lines: a job can overwrite its own last line. Output is cut at 32 MB, and the Linux side checks that |
| fake the result of another job | Each job has its own connection, and the agent reports its exit code (not safe against root in the guest, see above) |

Know these too:

- Every program on the PC can reach the relay's loopback port (`relay_port`), or take it while the relay is not running. Both ends therefore prove that they have the key, without sending it, before anything is sent or believed. Without the key a program learns the version of the guest and can keep `pc-run` from getting through, nothing else.
- With `tray_port`, which is off by default, every program on the PC can read the list of jobs at a second loopback port: worktree names, the start of each command with values that look secret left out, reasons, times and memory. The relay reads nothing from that port. [Who can see the jobs](docs/tray.md#who-can-see-the-jobs).
- The `pause_file` on the PC can delay your jobs or stop them, and nothing else. It counts for at most 12 hours from the beginning that stands in it; whoever may write it can write it anew, and so hold your jobs for as long as he likes. By default only the account that `pc-run` logs in with, and the administrators, can write it. `pc-run` reads at most a kilobyte of it, and takes three plain values from it.
- Programs that run under your own account on the PC, or as administrator, can read the key.
- `pc-run` brings its script for the PC as a file into `.pc-run` in the profile of that account. A command reads it, compares the SHA-256 of the bytes that it read and runs those: a file that somebody changed there does not run. The values of your configuration stand in that command and may hold no quote, `$` or other sign that PowerShell reads.
- Members of the group Hyper-V Administrators can stop, change and look into every virtual machine of the PC. Who may write into the `folder` of one of the `neighbours` can keep the guest off with new files there.
- A job decides its own exit code and output. What `--get` brings back was written by the job: look at it before you run it.
- The secret search knows common patterns only. It can miss a secret, see [Known gaps](#known-gaps).
- The approval by origin protects against mistakes, not against a program on your Linux machine that changes the origin.

## What goes

Three states of the project go, each with all of its files except those named below:

- your files as they are now,
- your last commit,
- the merge base of your branch with main.

So **a file that your branch deleted still goes**, also when it is ignored since: the merge base has it. A file that was wrongly committed on main has to be named in `keep`, or leave main before you branch. Other commits are not sent.

Beside the jobs, two commands send all files of one commit, except those that stay by the rules below. Both say how many files of which commit they are before they send them:

- `pc-run --layer NAME`: the files of `origin/main`, or of the commit after `--from`, with the packages,
- `pc-run --refresh`, only for an environment with `"base": true`: the files of `origin/main`, on the guest's boot CD.

## What stays on your machine

The first rule that fits counts. `pc-run` names the files it held back, with the reason, except ignored ones: the first eight, or all with `--verbose`. Its last line has their number.

1. **`keep`** in your `environments.json`: these patterns never go, whatever else is set; capital letters do not count. That holds from the moment you write them. What is on the PC already is not changed: a layer keeps its files until `pc-run --layer NAME` and `--refresh` made another and the guest started with it, the boot CD of an environment with `base` until `--refresh` and that start. `--look` and every job say so when the rules of now would leave another tree.
2. **A key or token in the name** of a file or folder. The name is cut wherever `pc-run` prints it.
3. **A name that looks secret:** `.env*`, private keys, credential files, files in folders such as `secrets` or `.ssh`, whatever the case of the folder's name. Committed or not. `send` can free a committed one. Source code in such a folder (`secrets/client.ts`, `secrets/README.md`) goes once git knows it, for it is often a feature with that name; before that it stays.
   **A name that may hold data** stays in the same way: `*.csv`, `*.db` with what belongs to it (`*.db-wal`), `*.sqlite*`, `*.dump`, `*.wav`, `*.mp3`, `*.m4a`, also packed with gz, bz2, xz or zst; and of `*.sql` what is packed or has `dump`, `backup`, `export` or `snapshot` at the start or the end of its name, dates and a plural `s` aside. With `"trust_main": true` these go, and so do `token.json`, `cookies*.txt`, `*cookies.txt` and templates such as `.env.example`.
4. **A copy** of a file that stays by rule 1, 2 or 3, under any other name. It is known by its content. This holds for originals that are committed (on main, on your branch or once in one of its commits), staged, changed after that, untracked or ignored, for the target of a link with such a name, for the files below a link to a folder such as `.aws`, and for a copy that differs only in Windows line ends, in either direction. A file that a git filter of the repository changes (git-crypt) goes as git holds it; a copy of it as it lies in your folder stays. LFS files are no secret.
5. **A key or token in the content**, as UTF-8 or UTF-16, and in a `*.sql` file (also `.psql`, `.pgsql`, `.mysql`, `.sql.txt`) the rows of a database: `COPY ... FROM stdin` with a row after it, or 100 and more after `INSERT` or `REPLACE` at the start of a line (not with `"trust_main": true`). With `"trust_main": true` only what differs from main is searched. A file over 100 MB is not searched, and stays.
6. **New files:** what git ignores; what the `.gitignore` files of main or of the merge base ignore, or your own ignore list, although the branch does not; what is no source by its name and unknown to git; what is over 20 MB. New files that go are named before each job. A repository without a main (`origin/main`, `origin/master`, `origin/HEAD`, or a local `main` or `master`) has no such second opinion: there only your own list counts beside the rules of now. The first of these names that is there counts as main, also for `--layer`: whoever may push a branch called `main` to a repository whose main branch has another name decides it.
7. **A file whose git filter** (git-crypt, LFS) is not set up in the repository, once it differs from the index.
8. **The files of a submodule.** Only the id of its commit goes.

A file from the guest (`--get`) never gets a name that rules 1 to 3 hold back, except one that only may hold data, for a table can be a result; and never takes the place of a file that the job did not get: one that stayed by these rules, or one of another repository inside the project. The one exception are ignored files below a path that git ignores itself, such as `--get dist` for a build, and only when main and the merge base both ignore that path too, or your own ignore list does. Without a common commit main alone counts. What this knows of main is what your machine last fetched.

An exact path in `send` passes rules 3, 4 and 5; a pattern there passes only rule 3. Only your installed `environments.json` counts, never a file of the repository.

A command, variable or path with a key or token in it is refused.

To find copies, `pc-run` computes a hash of the originals on your machine at each job. Neither these files nor their hashes are sent or kept. What it found in the files that may go is remembered by their git id, for all projects, and only after it has computed that id from what it read; a repository is refused when `pc-run` reads a file in it where the two differ.

## Who approves

Only an entry in your installed `environments.json` lets a repository go. `pc-run --connect` writes one, and only after the word `yes` at a terminal: a pipe is not asked, and what was typed before the question does not count. It never decides by itself

- that the files may go, or which of them stay,
- `send` and `trust_main`: it does not write them; an entry that has them shows the lists with them before you join it,
- that a project joins an entry with others, or which of several lock files counts,
- anything that the repository's own `.pc-run.json` asks for: `--connect` shows it and does not follow it.

The jobs do follow that file: its `prepare` runs before each job and its `env` sets variables, both in the sandbox on the PC, and every branch can change them. It cannot approve a repository, free a file, or choose an environment that does not name the repository.

`pc-run --forget NAME` takes the approval back, and the layer with the files of main on both machines. The work disk of the guest and its boot CD stay on the PC until the guest starts the next time. The file from before stays beside `environments.json` and still has the entry.

Packages are put together on your Linux machine, in a throwaway container without a folder, a secret or the Docker socket of that machine. **It has no network.** Its only way out is a small proxy, `door.py`, over a socket: http and https to public addresses. Closed are all private ranges, the Linux machine itself, every address in a network that one of its cards is in, also a public one, and in a cloud 169.254.169.254 with the machine's keys and Azure's 168.63.129.16. **It does not recognise** a range of public addresses that only a route or a VPN leads to, nor the outside address of your own router. A name is looked up once, by the proxy, and the connection goes to the address that was checked. For npm, pnpm, pip and uv only the hosts of the lock file and of the recipe are open, those that `--connect` showed before the yes. `"build_local"` and `"build_proxy"` in `config.json` open more, and are off; behind a proxy `pc-run` cannot see to which address a name leads. Install scripts are turned off, npm takes no package from git, and pnpm runs no pnpmfile unless the entry names one itself. Still, count on code of packages running there. It sees the files named in the entry, and can send them to the hosts that are open.

**The lock files are checked before a build:** each package needs a checksum and an https address, or is listed there as part of the archive of a package that has both. A lock file can say that falsely, and npm would then fetch such a package without a checksum, though still only from one of the agreed hosts. Every lock file that the recipe would install has to be one of the `"inputs"`, and what `pc-run` cannot read as the package manager writes it is refused, with the name. A changed lock file asks for a new yes only when packages come from another host, a file of another kind goes into the build, or the commit is not on main or an older one. **So whoever may change the lock file on main decides which packages of the same hosts are installed**, also ones made yesterday; `pc-run --renew` builds them without a person. What a package does is not looked at. The image of the container is made by `docker build` with Docker's own network.

A recipe of your own is not checked and not asked about when it is built by `--layer`: you wrote it. `--renew` never builds one, also when it only stands in for a file of ours, such as your own `npm.sh`; and once it is built, an earlier yes for one of our recipes counts no more. A program that runs under your account can type `yes` into a terminal of its own, just as it can change the file: the approval protects against mistakes and against a repository, not against such a program.

`--look`, `--connect` and `--check` print names from the repository and words from the PC with every control character and every sign that turns the direction of text as a `?`. A name that is more than letters, digits and `. _ - / @ +`, and all words of a `.pc-run.json`, stand in quotes, with single spaces, cut at 200 characters with a mark, and marked when they are not plain ASCII.

## Known gaps

- A branch that has a file of an ignored name committed makes git know it; what you write into that file then goes.
- **A folder that came with a `.git` of its own**, as in an unpacked archive, is as dangerous for `pc-run` as for git: its `.git/config` can name commands (filters, and since git 2.54 hooks), and also the address of a repository that you approved. As long as a repository is not approved, `--look` and `--connect` start none of its commands; afterwards a job runs the filters, on your Linux machine, as `git status` would. Hooks never run. Clone a repository instead, or read that file first. Files of a project that only look like a git directory are refused.
- The search for keys and tokens knows common patterns. A password in a sentence, or a token of an unknown service, is not found. A `?token=` in an address is found only in the lock files of npm, pnpm, yarn 1 and uv, and after pip's `--index-url`.
- A changed copy of a held-back file is a new file: only rule 5 can still stop it. The same goes for a copy inside an archive, a picture or another encoding, and archives are not opened.
- **Rows in a `*.sql` file** are known by the start of a line only. Rows from `SELECT ... UNION ALL`, an `INSERT` or `COPY` with a comment before or in it, a `COPY` over several lines, and a dump whose name goes on after that word with more than a date (`prod_dump_final.sql`) go. Name such files in `keep`.
- Very small and common contents (an empty file, `{}`) are not treated as copies. Nor does a held-back file count as an original while it has the content of a template on main that may go (a `.env` just made from `.env.example`), or of a file there that `send` frees.
- **Older history is not searched for originals.** Looked at are main, the merge base, and every commit of your branch. A `.env` that an old commit of main renamed to `notes.txt` is an ordinary file, and only rule 5 can stop it.
- A `.env` that an earlier commit of your branch held and a later one deleted is known by its exact content only: a copy with other line ends goes.
- Source code in a folder for secrets is not held back once git knows it: a `secrets/passwords.md` that is committed goes. Name it in `keep`.
- A link to a folder with a harmless name is not followed, so copies of what lies behind it are not recognised. Behind one for secrets at most 5000 files are looked at, and no further links to folders; then `pc-run` names the link.
- An ignored file with a harmless name is no original: a copy of it that is not ignored goes.
- Originals below `.git`, `node_modules`, `site-packages` and `__pycache__` are not looked at, nor those over 20 MB that only `keep` names.
- **Copies of tables, databases and recordings** are known fully only for originals that git has as they are, and there by their exact content: a copy with other line ends goes. Of ignored, new and changed ones the smallest are read, 20 MB in all for each job; a copy of any other is an ordinary file. A held-back file that cannot be read is named, because its copies are not recognised.
- A link travels as the path it holds, not as what it points to.
- The names of the files that go are visible to the job. Everybody who uses the same guest key sees in `--status` the name of your worktree's folder, the first 60 letters of your command, without values that look secret, and the reason you gave with `--urgent` or `--first`.
- Programs that run under your account on the PC, and its administrators, can read the guest's key and everything a job brings there.
- Who may use Docker on the Linux machine can become root there, so an account that builds layers is as good as root. The ssh key has all rights of its account on the PC, and `pc-run` limits nothing of that for other programs that can read it.
- The members of the group Hyper-V Administrators on the PC can stop and change every virtual machine there, this one too, and look into it.
- Who may write into the `folder` of one of the `neighbours` can keep the guest off, by a new file every few minutes.
- A job that becomes root in the guest can read and change the other jobs of that boot.
