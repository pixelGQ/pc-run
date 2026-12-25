//! What a raw command does, in a word: tests, types, style, a build or pictures. Machines report the command as it was typed,
//! often cut in the middle, and that says little to a person. The first word that names a kind of work decides; commands
//! that only bring something along, such as `cd` or `echo`, are passed over.

use super::NAME;
use crate::text;
use serde::Serialize;

#[derive(Clone, Copy, Debug, PartialEq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum Kind {
    Tests,
    Types,
    Style,
    Build,
    Pictures,
    /// None of these, but a file with a script.
    Script,
    Command,
}

#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct Work {
    pub kind: Kind,
    /// The script's file or the program; empty for the kinds that say enough, and when there is none.
    pub name: String,
}

const TESTS: &str = "test tests unittest pytest vitest jest e2e playwright nextest ctest smoke spec";
const TYPES: &str = "tsc vue-tsc typecheck type-check types mypy pyright";
const STYLE: &str =
    "lint eslint oxlint stylelint shellcheck clippy ruff biome fmt oxfmt rustfmt gofmt format prettier black";
const BUILD: &str = "build compile bundle webpack vite rollup esbuild installer";
const PICTURES: &str = "picture pictures screenshot screenshots shot shots preview";
const KINDS: [(Kind, &str); 5] = [
    (Kind::Tests, TESTS),
    (Kind::Types, TYPES),
    (Kind::Style, STYLE),
    (Kind::Build, BUILD),
    (Kind::Pictures, PICTURES),
];
const BESIDES: &str = "echo printf export set unset mkdir rm cp mv ls cat head tail sleep true false tar gzip base64 git source \
    pwd test [ pushd";
/// What can stand in front of a command, and what is none.
const BEFORE: &str = "do then else if while time sudo env exec bash sh";
const SHELL: &str = "for case esac done fi";
const SCRIPTS: [&str; 9] = [".sh", ".py", ".js", ".mjs", ".cjs", ".ts", ".rb", ".pl", ".ps1"];

fn among(list: &str, word: &str) -> bool {
    list.split_ascii_whitespace().any(|one| one == word)
}

impl Work {
    /// Whatever could be a value and not a name is left out: a command can hold a password anywhere.
    pub fn of(command: &str) -> Self {
        let escapes = command.contains('\\');
        let command = without_values(command);
        let command = in_a_shell(&command);
        let parts: Vec<Vec<&str>> = command.split([';', '|', '&', '(', ')', '`']).filter_map(words).collect();
        if let Some(kind) = parts.iter().flatten().find_map(|word| kind(word)) {
            return Self { kind, name: String::new() };
        }
        let is_file = |name: &&str| SCRIPTS.iter().any(|end| name.len() > end.len() && name.ends_with(end));
        if let Some(script) = parts.iter().flatten().filter_map(|word| name(word)).find(is_file) {
            return Self { kind: Kind::Script, name: text::clean(script, NAME) };
        }
        let programs = parts.iter().filter_map(|words| words.first()).filter(|word| !among(SHELL, word));
        let named = |word: &str| word.starts_with(|char: char| char.is_ascii_alphabetic() || "./~".contains(char));
        // Behind a quote or a variable nobody can tell a program from the rest of a value.
        let is_plain = |word: &&str| {
            let before = &command[..word.as_ptr().addr() - command.as_ptr().addr()];
            !escapes && !before.contains(['\'', '"', '$'])
        };
        let program = programs.into_iter().find(|word| named(word)).filter(|word| is_plain(word));
        let name = program.and_then(|word| name(word)).map(|name| text::clean(name, NAME));
        Self { kind: Kind::Command, name: name.unwrap_or_default() }
    }
}

/// The last part of a path, if it is a plain name: `user:password@host` is none.
fn name(word: &str) -> Option<&str> {
    let last = word.rsplit(['/', '\\']).next()?;
    let is_plain = |char: char| char.is_alphanumeric() || "._-+".contains(char);
    (!last.is_empty() && last.chars().all(is_plain)).then_some(last)
}

/// Without what stands in quotes after a `=`, as in `KEY='...'` or `--key="..."`, also when the end is cut off.
fn without_values(command: &str) -> String {
    let (mut left, mut rest) = (String::new(), command);
    while let Some(at) = rest.find(['\'', '"']) {
        let (before, quoted) = rest.split_at(at);
        let (quote, inside) = quoted.split_at(1);
        left.push_str(before);
        if left.ends_with('=') {
            rest = inside.split_once(quote).map_or("", |(_, after)| after);
        } else {
            left.push_str(quote);
            rest = inside;
        }
    }
    left + rest
}

/// What `bash -c '...'` runs.
fn in_a_shell(command: &str) -> &str {
    let mut words = command.split_ascii_whitespace();
    let is_shell = matches!(words.next(), Some("bash" | "sh"))
        && words.next().is_some_and(|option| option.starts_with('-') && option.ends_with('c'))
        && words.next().is_some_and(|word| word.starts_with(['\'', '"']));
    command.split_once(['\'', '"']).filter(|_| is_shell).map_or(command, |(_, inside)| inside)
}

/// One simple command without its options and variables. None for one that only brings something along.
fn words(command: &str) -> Option<Vec<&str>> {
    let mut words = command
        .split(|char: char| char.is_whitespace() || "'\"{}!".contains(char))
        .filter(|word| !word.is_empty() && !word.starts_with(['-', '<', '>', '$']) && !assigns(word))
        .skip_while(|word| among(BEFORE, word))
        .peekable();
    // A line break after it can have become a space: what follows the folder is the next command.
    while words.peek() == Some(&"cd") {
        words.next();
        words.next();
    }
    let brings = among(BESIDES, words.peek()?);
    (!brings).then(|| words.collect())
}

/// `NAME=value`
fn assigns(word: &str) -> bool {
    word.split_once('=').is_some_and(|(name, _)| {
        !name.is_empty() && name.bytes().all(|byte| byte.is_ascii_alphanumeric() || byte == b'_')
    })
}

/// By the parts of a path or name: `apps/shop/tests/cart.py` and `npm run test:unit` are tests, `test-tools` is not.
fn kind(word: &str) -> Option<Kind> {
    word.split(|char: char| !char.is_ascii_alphanumeric() && !"_-".contains(char)).find_map(|part| {
        let part = part.to_ascii_lowercase();
        if part.starts_with("test_") || part.ends_with("_test") {
            return Some(Kind::Tests);
        }
        KINDS.iter().find(|(_, words)| among(words, &part)).map(|(kind, _)| *kind)
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn commands_in_a_word() {
        let known: [(Kind, &[&str]); 5] = [
            (
                Kind::Tests,
                &[
                    "npm run test, unit",
                    "node apps/shop/test/e2e/run.mjs cart-fill",
                    "python3 -IB tools/test_cart.py 2>&1 | ta",
                    "cd backend python -m pytest -q",
                    "r=0; for t in test_cart.py test_blog.py; do",
                    "TYPES=1 cargo test --locked",
                ],
            ),
            (Kind::Types, &["pnpm --filter @shop/test-tools run typecheck; echo tests $?", "npx tsc --noEmit"]),
            (Kind::Style, &["pnpm exec oxfmt --check tests", "cd build && ruff check .", "cargo clippy"]),
            (
                Kind::Build,
                &["bash -c 'pnpm exec turbo run build --filter=@shop/test", "bash -c '(cd tests && npx vite"],
            ),
            (Kind::Pictures, &[": shots cart; mkdir /tmp/shots && echo /Td6W", "node tools/screenshot.mjs"]),
        ];
        for (kind, commands) in known {
            for command in commands {
                assert_eq!(Work::of(command), Work { kind, name: String::new() }, "{command}");
            }
        }
    }

    #[test]
    fn the_rest_is_a_script_or_a_command() {
        for (command, kind, name) in [
            ("set +o pipefail; bash apps/shop/zz-time.sh", Kind::Script, "zz-time.sh"),
            ("rc=0; python3 -I -B tools/release.py -", Kind::Script, "release.py"),
            ("echo \"node $(node -p process.versions.node)\"; cd apps/", Kind::Command, ""),
            ("for v in ${!SHOP_@}; do case $v in *_X) unset $v;; esac", Kind::Command, ""),
            ("if ./node_modules/.bin/thing; then", Kind::Command, "thing"),
            ("bash -c '(cd apps/shop && ./node_modules/.bin/thing --fast", Kind::Command, "thing"),
            ("echo /Td6WFoAAATm1rRGAgAhARwAAAAQz1jM4FJDF2", Kind::Command, ""),
            ("cd", Kind::Command, ""),
            ("", Kind::Command, ""),
            ("<img src=x onerror=alert(1)>", Kind::Command, ""),
        ] {
            let work = Work::of(command);
            assert_eq!((work.kind, &*work.name), (kind, name), "{command}");
        }
        assert!(Work::of(&"x".repeat(500)).name.chars().count() <= NAME);
    }

    #[test]
    fn a_value_is_no_name() {
        for (command, name) in [
            ("API_KEY=\"hunter2\" ./deploy prod", "deploy"),
            ("API_KEY='hunter2' ./deploy prod", "deploy"),
            ("API_KEY=hunter2 ./deploy prod", "deploy"),
            ("API_KEY='a'\"hunter2\" ./deploy", "deploy"),
            ("export API_KEY=\"hunter2\"; ./deploy", "deploy"),
            ("export API_KEY=\"a;hunter2 b\"; ./deploy", "deploy"),
            ("env API_KEY='a hunter2' ./deploy", "deploy"),
            ("bash -c 'API_KEY=\"hunter2\" ./deploy", "deploy"),
            ("API_KEY=\"a hunter2", ""),
            ("API_KEY=\"a \\\"b hunter2\" ./deploy", ""),
            ("API_KEY=a\\ hunter2 ./deploy", ""),
            ("API_KEY=x\"a hunter2\" ./deploy", ""),
            ("API_KEY=$(cat a) hunter2", ""),
            ("echo \"a; hunter2 b\"", ""),
            ("bash -c ./deploy 'hunter2'", "deploy"),
            ("./deploy hunter2 --key hunter2 --key=\"hunter2\"", "deploy"),
            ("curl https://user:hunter2@example.org/x", "curl"),
            ("https://user:hunter2@example.org", ""),
            ("curl https://user:secret@example.sh", "curl"),
        ] {
            assert_eq!(Work::of(command), Work { kind: Kind::Command, name: name.into() }, "{command}");
        }
        let script = Work { kind: Kind::Script, name: "release.py".into() };
        assert_eq!(Work::of("API_KEY=\"hunter2.py\" python3 tools/release.py"), script);
    }
}
