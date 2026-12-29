# Use it in your checks

`pc-run -- <command>` ends with the exit code of your tests. So it fits wherever a test command stands today. Pick what you need:

[Русский](ru/in-your-checks.md)

- [An npm script or a Makefile](#an-npm-script-or-a-makefile)
- [Fall back to Linux when the PC is off](#fall-back-to-linux-when-the-pc-is-off)
- [Before every push: a git hook](#before-every-push-a-git-hook)
- [Coding agents](#coding-agents)
- [GitHub Actions](#github-actions)
- [Reports, screenshots, builds](#reports-screenshots-builds)

The project has to be [connected](connect-a-project.md) first.

## An npm script or a Makefile

`package.json`:

```json
{
  "scripts": {
    "test": "vitest run",
    "test:pc": "pc-run -- npm test"
  }
}
```

`Makefile` (the second line begins with a tab):

```make
test-pc:
	pc-run -- make test
```

Leave the old command as it is and add a new one beside it. Whoever has no `pc-run` goes on as before.

## Fall back to Linux when the PC is off

Exit code 75 means: the PC gave no result. Your tests did not fail, they have none. This script then runs them on Linux; save it as `test.sh`:

```sh
#!/bin/sh
# On the PC when it is there, else here.
pc-run --wait 5 -- npm test
code=$?
if [ "$code" -eq 75 ]; then
    echo "No PC, so the tests run here." >&2
    exec npm test
fi
exit "$code"
```

`--wait 5` tries for 5 minutes when the PC is off or full. Do not treat other codes as "no PC": 78 means that `pc-run` refused, and its message says what to mend.

## Before every push: a git hook

Put this into `.githooks/pre-push` in your project:

```sh
#!/bin/sh
# No push with red tests. In a hurry: git push --no-verify
exec pc-run -- npm test
```

```sh
chmod +x .githooks/pre-push
git config core.hooksPath .githooks     # once in each clone
```

The job tests your folder **as it is now**, with changes that are not committed, and not exactly the commit that you push. When the PC is off, the hook ends with 75 and git does not push. If that happens often, let the hook call the script from [above](#fall-back-to-linux-when-the-pc-is-off) instead.

## Coding agents

Several agents on one small Linux machine slow each other down as soon as they test. With `pc-run` their jobs wait in one queue on the PC. Tell them in the file that they read, such as `AGENTS.md` or `CLAUDE.md`:

```markdown
## Tests

Run tests, type checks and builds on the PC: `pc-run -- <command>`, for example `pc-run -- npm test`.
- Uncommitted changes go along, no commit is needed. A new file that is no source code goes only after `git add -N <file>`.
- The exit code is that of the command. 75: no result from the PC, try once more with `--wait 20`. 78: refused, read the message.
- There is no internet in it. Never install packages there.
- One job for one round of edits, not one for each file. The check that a merge waits for: `pc-run --first "<which merge>" -- <command>`.
- Do not change `~/.config/pc-run`. If `pc-run` refuses the project, tell the person.
```

- Each agent can work in a git worktree of its own; the queue shows the name of its folder. `pc-run --status` lists who runs, who waits and what for. Projects take turns, and within a project the agents do, so one with many jobs or many worktrees does not hold up the others: [the queue](reference.md#the-queue).
- An agent cannot connect a project by mistake: `--connect` asks at a terminal and writes nothing without one. It is no wall, though. A program that runs under your account can change your files, these settings too.

## GitHub Actions

For a **private** repository with a self-hosted runner on your Linux machine. The runner has to run under the account in which `pc-run` is installed.

```yaml
name: test
on: [push]
jobs:
  test:
    runs-on: self-hosted
    timeout-minutes: 60
    steps:
      - uses: actions/checkout@v6
        with:
          fetch-depth: 0        # pc-run needs to see where the branch left main
      - run: ~/.local/bin/pc-run --wait 20 -- npm test
```

> **Never on a public repository.** There anybody can open a pull request, and a self-hosted runner then runs their code on your Linux machine, before `pc-run` has anything to say. [GitHub warns of this too](https://docs.github.com/actions/reference/security/secure-use).

We have not tried this with a runner yet. Another CI works the same way if its jobs are shell commands under your account; `pc-run --look` in the job tells whether it recognises the project.

## Reports, screenshots, builds

What a job writes is deleted with its copy. Say what you want to have back:

```sh
# Everything that the job puts into $PC_RUN_RESULTS, also when the tests fail
pc-run --pictures reports -- 'npx vitest run --reporter=junit --outputFile="$PC_RUN_RESULTS/junit.xml"'

# A folder at its usual place, only when the command passed
pc-run --get dist -- npm run build
```

`reports` has to be new, empty, or filled by `pc-run` before. For `--get`, git should ignore the folder on main, as it does with `dist/`. The details: [Reference](reference.md#options).
