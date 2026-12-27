# Queue folder: several projects take turns on one PC

Projects that test on the same PC can share one queue without a service: a folder in which the names, times and open
handles of files are the whole state. This page describes protocol 1 as far as a reader needs it. The program only looks:

```text
"sources": [{ "kind": "queue", "name": "Shared queue", "folder": "C:\\Tests\\queue-1" }]
```

If you only want to see your own jobs, [status files](status-files.md) are simpler.

## The files

Times are those of the files, in UTC. `<project>` is `a-z`, `<number>` has ten digits, `<job>` is 32 digits `0-9a-f` and stays
the same from the first question to the end. `<note>` is a short word of `a-z`, `0-9` and `-`, such as `pull-request-412`; a lone
`-` means none.

| Name | Means |
| --- | --- |
| `wait.<number>.<project>.<MB>.<threads>.<passed>.<job>.<note>` | a job that waits. Made: since when. Written: its last question; it asks again every few seconds |
| `run.<project>.<MB>.<threads>.<minutes>.<job>.<note>` | a job that has its turn since the file was made, for at most `<minutes>` |
| `cancel.<job>` | somebody has ended this job before its time |
| `served.<project>.<number>` | the number of the project's last job that got a turn |

`<passed>`, one digit, is how many went past the job, `<MB>` and `<threads>` are what it takes. Any other name (`gate`, `start`, `end`,
`together`, `memory-wanted`) belongs to those who take turns, and a reader passes over it.

## How to read it

1. **Who runs.** A job keeps its `run` file open and shares it with nobody. Open it for reading and share reading, writing and
   deleting: refused as "in use" means that the job lives. If it opens, the job is dead. Its content is then the 36 characters
   of the id of the virtual machine that it started, and until its longest time is over that machine may still be on, so it
   counts. Empty or shorter: it is over.
2. **Who waits.** A `wait` file that was not written for 60 seconds belongs to a job that is gone.
3. **In which order.** First the project whose `served` number is the lowest (none counts as 0), inside a project the lowest number
   of its own. Clock times do not decide. This is the order of the line; a job that does not fit beside those that run can
   be passed.
4. **Numbers over 9000000000** are nobody's: pass over the file.
5. Files come and go while you read. One that has vanished after you listed the folder is no error; a job can have both files
   for a moment, and then it runs.

The project `alone` is a booking: whoever takes a turn under this name has the whole PC.

Do not keep a handle, write, rename or lock anything in the folder. What the program shows of a job is its project, its note, the
two times and the memory.

## The pause

Whoever gives out turns reads the [pause file](../README.md#the-pause-file) before each one. While it is valid nobody gets a turn,
jobs that wait keep their place, and those that run end normally or, with `stop` as `true`, at once.
