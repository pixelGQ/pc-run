# History: who waited, how long and why

The program follows every job it sees and writes one line when the job is over. It only watches: whoever starts jobs does not know
about it. The files are in `%LOCALAPPDATA%\local.test-queue.tray\history`, one for each day of the wall clock, `2026-01-31.jsonl`.
The last thirty days are kept, at most 4 MB for each; a full day takes no more lines. Nothing is sent anywhere. The uninstaller leaves the folder, up
to 120 MB, and the settings where they are, unless it is told to delete the program's data: the tick in its window or `/DELETEAPPDATA`.

No command stands in it, because one can hold a password: only the kind of work, with the file's name for a script (`tests`, `script release.py`,
`command`), the project and the folder or note of the job.

## Lines

All times are seconds since 1970, UTC. A key that is missing is unknown or empty.

`{"job":{...}}`, one for each job:

| Key | Meaning |
| --- | --- |
| `project`, `tree`, `work` | whose it is, its folder or note, what kind of work |
| `kind` | missing for a job in the shared machine, `check` for one with a machine of its own, `booking` for the whole PC |
| `way` | `first` or `urgent` |
| `came`, `started`, `ended` | without `came` it ran already when it was seen first; without `started` it never ran |
| `again` | how often it had to begin again |
| `end` | `passed`, `failed`, `stopped`, `no_result`, or `unknown`: it is over and nobody said how |
| `lost` | why there is no result: `left` (the line, before its turn), `machine` (went off with its jobs), `died`, `time`, `memory`, `disk`, `client`, `packages`, `taken_back`, `silent`, `other` |
| `waited_for` | seconds for each reason that was known: `turn`, `place`, `tree`, `processors`, `memory`, `disk`, `kept`, `check`, `booking`, `later`, `paused`, `restart` |
| `rules` | `"same"`, or `{"instead":[project, tree]}`: what the rules would have started at that moment |
| `rules_start` | when they would have started it first, if that was at least 15 s before its real start |

`{"pc":{...}}`, once a minute: `at`, `free_mb`, `busy` (processors in use, with all virtual machines), `small`, `large` (jobs that run), `waiting`.

`cargo run -p queue-engine --example report -- <folder>` sums the days up.

## How far to trust it

- The program looks every ten seconds. A shorter job may never be seen, unless its machine tells about it afterwards.
- A job that is gone from the line of a machine is `unknown`, not `left`: it may have started and ended between two looks.
- `processors` is what was reserved for a job, not what it used, and so are the percentages of a day. A job without the number counts as one processor.
- Of one source at most 200 new jobs at once and 5 a minute after that are followed; the memory holds the latest 5,000.
- An end is only as good as what the source says. The [queue folder](queue-folder.md) tells none, a [machine](greeting.md) does when it sends `ended`.
- The rules are asked about the real situation at each start, not about the one that their own earlier choices would have led to.
  So `rules` says how often they differ, and only a replay says what all of it would have changed.
- For a job in the shared machine they judge the order alone until the machine says what each job needs. For one with a machine of its
  own they do not judge memory, because the shared machine gives some back and nobody says how much.

The rules themselves are in `engine/src/rules.rs`, their answers case by case in `engine/cases/queue-cases.json`.
