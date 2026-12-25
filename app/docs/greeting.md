# Greeting: a machine that tells its jobs

A machine behind a port of this PC, 127.0.0.1, greets every connection with one frame: the letter `H`, the length in 4 bytes, big-endian, and JSON.
The program sends nothing and closes. Nobody there, or no whole frame within three seconds, means that the machine is off, which is nothing wrong.

```text
"sources": [{ "kind": "greeting", "name": "Test machine", "port": 45000, "project": "shop" }]
```

## Lines for people

`running` is a list of lines `owner: command, 12 s`, `queued` one of `owner: command, waiting 12 s`, in the order in which they start.
After the owner there can be `urgent (why): ` or `first (why): `, at the end `and 30 s of a pause`.

| Key | | Meaning |
| --- | --- | --- |
| `slots` | | the most jobs at a time |
| `for_new`, `processors` | | processors for all jobs together now |
| `memory_for_jobs_mb` | | memory for all jobs together |
| `why` | | what the first of the waiting ones waits for; it begins with `a place`, `processors`, `memory`, `room on the` or `the guest restarts` |
| `memory_mb` | | what the machine takes of the PC |

## The same exactly

A machine that also sends these is read by them, and the lines are left aside:

- `boot`: a word that is another one after each start of the machine.
- `jobs`: `[{"n":7,"owner":"shop-cart","title":"npm test","state":"running","age_s":12,"waited_s":40,"pause_s":0,"usual_s":70,"mb":800,"processors":1.4,"way":"","reason":""}]`.
  `n` is the number of the job since the start of the machine, `state` is `running` or `waiting`, `age_s` the time in that state and `waited_s` the one before the start, both without `pause_s`, the wait in a pause, `usual_s` what the same command took last time or null.
- `ended`: the last ones, `[{"n":6,"owner":"shop-cart","title":"npm test","waited_s":30,"ran_s":100,"ago_s":5,"end":"none","why":"memory"}]`.
  `end` is `passed`, `failed`, `stopped` or `none`; `why` is for `none`: `memory`, `disk`, `time`, `client`, `packages` or `taken-back`.

A job that is cut off or whose machine starts anew comes again with a new `n`. It is known by its owner, its title and its arrival, which is now without
`age_s`, `waited_s` and `pause_s`, so whoever sends it again also says how long it has waited in all. An end with `memory` or `taken-back` counts
only when the job has not come back after two minutes.

Unknown keys are ignored, and an entry that is not of this form is passed over. A command can hold a password, so it is neither shown nor written:
the window says the kind of work, such as "Tests", and the file's name of a script.
