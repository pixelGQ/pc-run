# Встроить в свои проверки

`pc-run -- <команда>` завершается с кодом выхода ваших тестов. Поэтому эту команду можно поставить везде, где сейчас стоит команда тестов. Выберите, что вам нужно:

[English](../in-your-checks.md)

- [npm-скрипт или Makefile](#npm-скрипт-или-makefile)
- [Запасной вариант, когда ПК выключен](#запасной-вариант-когда-пк-выключен)
- [Перед каждым push: git-хук](#перед-каждым-push-git-хук)
- [ИИ-агенты](#ии-агенты)
- [GitHub Actions](#github-actions)
- [Отчёты, скриншоты, сборки](#отчёты-скриншоты-сборки)

Сначала проект нужно [подключить](connect-a-project.md).

## npm-скрипт или Makefile

`package.json`:

```json
{
  "scripts": {
    "test": "vitest run",
    "test:pc": "pc-run -- npm test"
  }
}
```

`Makefile` (вторая строка начинается с табуляции):

```make
test-pc:
	pc-run -- make test
```

Старую команду не трогайте, новую добавьте рядом. У тех, кто не пользуется `pc-run`, всё останется по-прежнему.

## Запасной вариант, когда ПК выключен

Код выхода 75 означает: ПК не дал результата. Тесты не упали, результата у них просто нет. В этом случае такой скрипт запустит их на Linux. Сохраните его как `test.sh`:

```sh
#!/bin/sh
# На ПК, если он доступен, иначе здесь.
pc-run --wait 5 -- npm test
code=$?
if [ "$code" -eq 75 ]; then
    echo "No PC, so the tests run here." >&2
    exec npm test
fi
exit "$code"
```

С `--wait 5` команда повторяет попытки 5 минут, если ПК выключен или занят полностью. Не считайте другие коды признаком того, что ПК недоступен: 78 означает, что `pc-run` отказался выполнять задание, а в его сообщении сказано, что исправить.

## Перед каждым push: git-хук

Хук это скрипт, который git запускает сам. Положите в своём проекте в `.githooks/pre-push`:

```sh
#!/bin/sh
# Не отправлять код с красными тестами. Если спешите: git push --no-verify
exec pc-run -- npm test
```

```sh
chmod +x .githooks/pre-push
git config core.hooksPath .githooks     # один раз в каждом клоне
```

Задание проверяет вашу папку **в её текущем виде**, вместе с незакоммиченными изменениями, а не в точности тот коммит, который вы отправляете. Если ПК выключен, хук вернёт 75, и git не сделает push. Если это случается часто, пусть хук вызывает скрипт из [предыдущего раздела](#запасной-вариант-когда-пк-выключен).

## ИИ-агенты

Когда несколько агентов работают на одной небольшой машине с Linux, они тормозят друг друга, как только начинают запускать тесты. С `pc-run` их задания ждут в одной очереди на ПК. Напишите об этом в файле, который агенты читают, например в `AGENTS.md` или `CLAUDE.md`:

```markdown
## Tests

Run tests, type checks and builds on the PC: `pc-run -- <command>`, for example `pc-run -- npm test`.
- Uncommitted changes go along, no commit is needed. A new file that is no source code goes only after `git add -N <file>`.
- The exit code is that of the command. 75: no result from the PC, try once more with `--wait 20`. 78: refused, read the message.
- There is no internet in it. Never install packages there.
- One job for one round of edits, not one for each file. The check that a merge waits for: `pc-run --first "<which merge>" -- <command>`.
- Do not change `~/.config/pc-run`. If `pc-run` refuses the project, tell the person.
```

- Каждый агент может работать в своей рабочей папке (git worktree), очередь показывает её имя. `pc-run --status` показывает, чьи задания идут, чьи ждут и чего. Проекты чередуются, а внутри проекта чередуются агенты, поэтому один агент с множеством заданий или рабочих папок не задерживает остальных: [очередь](reference.md#очередь).
- Случайно подключить проект агент не может: `--connect` задаёт вопросы в терминале, а без терминала ничего не записывает. Но это не стена. Программа, запущенная под вашей учётной записью, может изменить ваши файлы, в том числе и эти настройки.

## GitHub Actions

Для **приватного** репозитория с собственным раннером (self-hosted runner, программа, которая выполняет задачи GitHub Actions) на вашей машине с Linux. Раннер должен работать под той учётной записью, в которой установлен `pc-run`.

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
          fetch-depth: 0        # pc-run должен видеть, где ветка отошла от main
      - run: ~/.local/bin/pc-run --wait 20 -- npm test
```

> **Никогда не делайте так в публичном репозитории.** Там любой может открыть pull request, и собственный раннер выполнит чужой код на вашей машине с Linux ещё до того, как `pc-run` сможет вмешаться. [GitHub тоже об этом предупреждает](https://docs.github.com/actions/reference/security/secure-use).

С раннером мы это ещё не пробовали. Другая CI-система работает так же, если её задачи это команды оболочки под вашей учётной записью. Узнаёт ли `pc-run` проект, покажет `pc-run --look` внутри такой задачи.

## Отчёты, скриншоты, сборки

Всё, что задание записало, удаляется вместе с его копией проекта. Укажите, что нужно вернуть:

```sh
# Всё, что задание положит в $PC_RUN_RESULTS, даже если тесты упали
pc-run --pictures reports -- 'npx vitest run --reporter=junit --outputFile="$PC_RUN_RESULTS/junit.xml"'

# Папка на её обычном месте, только если команда прошла успешно
pc-run --get dist -- npm run build
```

Папка `reports` должна быть новой, пустой или ранее заполненной самим `pc-run`. Для `--get` нужно, чтобы git в ветке main игнорировал эту папку, как обычно бывает с `dist/`. Подробности: [Справочник](reference.md#параметры).
