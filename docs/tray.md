# See your jobs in the tray

[Test Queue](../app/README.md) is a small program in the Windows tray. With it you see on the PC which jobs run and wait, and one button gives the PC back to you: jobs wait until you are done. `pc-run` works without it.

[Русский](ru/tray.md)

- [Settings on Linux](#settings-on-linux)
- [Settings on the PC](#settings-on-the-pc)
- [What the pause does](#what-the-pause-does)
- [Who can see the jobs](#who-can-see-the-jobs)
- [When it does not work](#when-it-does-not-work)

## Settings on Linux

**The pause needs nothing here.** `pc-run` already looks for the file `pc-run-pause.json` in the home folder of the Windows account that it logs in with.

**The list of jobs** is off until you give it a port. Add this line to `~/.config/pc-run/config.json`, after the first `{`:

```json
  "tray_port": 47502,
```

Then, when no job runs that you need:

```sh
pc-run --off
pc-run --setup
```

From the next job on, the PC tells its jobs at that port. `--setup` is needed because a small program on the PC, the relay, does it.

## Settings on the PC

Install [Test Queue](../app/README.md) in the Windows account that you use every day. Open its settings file, `%APPDATA%\local.test-queue.tray\settings.json`, and make it this, with your name in place of `NAME`:

```json
{
  "pause_file": "C:\\Users\\NAME\\pc-run-pause.json",
  "pause_readers_installed": true,
  "sources": [
    { "kind": "greeting", "name": "pc-run", "port": 47502, "project": "tests" }
  ],
  "projects": [
    { "key": "tests", "name": "Tests", "color": "#2457d6" }
  ]
}
```

If the file has other `sources` or `projects` already, add only the two inner lines to them. The program reads the file again by itself.

`C:\\Users\\NAME` is the home folder of the account that `pc-run` logs in with; `ssh my-pc '$HOME'` prints it.

**Two accounts.** If `pc-run` logs in with another Windows account than the one you sit at, your account may not write into that folder. Then take a folder that both know, and name it on both sides: `"pause_file": "C:/Tests/pc-run-pause.json"` in `config.json` on Linux, `"C:\\Tests\\pc-run-pause.json"` in the program. The folder must be there, its path may have no spaces, and it may not lie in the `folder` of `pc-run`. Both accounts must be able to read the file and yours to write it. Nobody needs more rights than that.

**Several projects.** All jobs count as the one project `tests` here. With `"owners": { "blog-": "blog" }` in the source, jobs from worktree folders whose names begin with `blog-` belong to the project `blog`. More: [settings of Test Queue](../app/docs/settings.md).

## What the pause does

- **Within about 15 seconds no job starts any more.** Commands say `the owner uses the PC until 20:30. This job waits and keeps its place`, and go on by themselves afterwards. The time is that of the Linux machine.
- **Running jobs end normally.** When the last one is through, the virtual machine turns itself off, so that you get its memory back.
- **"Stop them now"** turns the virtual machine off at once. The jobs that ran begin again from their start after the pause.
- **It ends** when you resume, at its time, or 12 hours after the beginning that stands in the file. A program that writes a new beginning makes it longer.
- **A waiting command waits as long as the pause.** A git hook or an agent does too. Ctrl-C ends one.
- It holds for everybody who runs jobs on this PC with `pc-run` 0.3 or later. `--pause` on Linux holds only for your account there. `pc-run --status` shows both.
- `--setup`, `--refresh`, `--layer` and the other commands for whoever looks after it do not wait for it.

You can write the file without the program too; its [form](../app/docs/pause.md#the-file) is one line of JSON. To look for it, `pc-run` asks the PC over the open ssh connection: once before a job, then every 9 seconds as long as jobs run or wait. `"pause_file": ""` in `config.json` turns that off.

## Who can see the jobs

**With `tray_port` every program on the PC can read the list**, those of other Windows accounts too. That is why it is off by default. The port answers on the PC only, not on the network, and it takes no orders. The [form of the list](../app/docs/greeting.md) is written down for other programs too. It holds:

- the names of your worktree folders and the reasons that you give with `--urgent` and `--first`;
- the first 60 letters of each command. Values after `=`, after words such as `token` or `password`, and what looks like a key are replaced by `...`. A secret that stands in a command as a plain word is not recognised;
- how long the jobs run and wait, their memory, and how the last 20 ended.

Output, files and variables are not in it. Without `tray_port`, only who has the key of the virtual machine sees anything.

**The pause file** can only delay your jobs or stop them. One lasts 12 hours at most, but whoever writes the file anew holds them for longer. In the home folder only that account and the administrators of the PC can write it. If you choose another folder, whoever may write there can pause your tests.

## When it does not work

| What you see | What to do |
| --- | --- |
| The program shows the machine as off | That is right when no job ran in the last minutes: the virtual machine turns itself off. During a job: was `--setup` run after `tray_port` was set, and is the port the same on both sides? |
| Still off during a job | Another program may have the port. Take another number on both sides, then `pc-run --off` and `pc-run --setup` |
| The program has no pause button | `"pause_readers_installed": true` is missing, or the path is not a full one to a `.json` file |
| The button is there, but jobs still start | `pc-run --status` says in its first line when it sees the pause. If it does not, the two sides name different files |
| `the file … on the PC cannot be read` | The account of `pc-run` may not read it, or the PC did not answer in time |
