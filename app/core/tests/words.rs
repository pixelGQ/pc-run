//! The words in both languages: each one is there twice, and none is left over from the other language.

use queue_core::board::{Icon, Picture};
use queue_core::source::Job;
use queue_core::words::{ENGLISH, Menu, RUSSIAN, hint, menu};
use std::collections::{BTreeMap, BTreeSet};
use std::iter::Peekable;
use std::str::Chars;

/// What stays as it is in a Russian text: names, a key of the settings file, and the language for `plural`.
const LATIN: [&str; 6] = ["Windows", "Steam", "sources", "ru", "Test", "Queue"];

#[derive(Debug, PartialEq)]
enum Token {
    Word(String),
    Text(String),
    Sign(char),
}

/// Enough of JavaScript for `texts.js`.
fn tokens(chars: &mut Peekable<Chars>, inside: bool, found: &mut Vec<Token>) {
    let is_word = |char: char| char.is_alphanumeric() || "_$".contains(char);
    let mut depth = 0;
    while let Some(char) = chars.next() {
        match char {
            '/' if chars.peek() == Some(&'*') => {
                let mut last = ' ';
                while let Some(char) = chars.next_if(|char| (last, *char) != ('*', '/')) {
                    last = char;
                }
                chars.next();
            }
            '/' if chars.peek() == Some(&'/') => while chars.next_if(|char| *char != '\n').is_some() {},
            '"' | '`' => text(chars, char, found),
            '}' if inside && depth == 0 => return,
            _ if is_word(char) => {
                let mut word = String::from(char);
                while let Some(char) = chars.next_if(|char| is_word(*char)) {
                    word.push(char);
                }
                found.push(Token::Word(word));
            }
            _ if char.is_whitespace() => {}
            _ => {
                depth += i32::from(char == '{') - i32::from(char == '}');
                found.push(Token::Sign(char));
            }
        }
    }
}

fn text(chars: &mut Peekable<Chars>, quote: char, found: &mut Vec<Token>) {
    let mut text = String::new();
    while let Some(char) = chars.next().filter(|char| *char != quote) {
        if char == '\\' {
            chars.next();
        } else if quote == '`' && char == '$' && chars.next_if_eq(&'{').is_some() {
            found.push(Token::Text(std::mem::take(&mut text)));
            found.push(Token::Sign('('));
            tokens(chars, true, found);
            found.push(Token::Sign(')'));
        } else {
            text.push(char);
        }
    }
    found.push(Token::Text(text));
}

/// For each language its keys, `why/turn`, and all pieces of text.
fn languages(script: &str) -> BTreeMap<String, (BTreeSet<String>, Vec<String>)> {
    let mut found = Vec::new();
    tokens(&mut script.chars().peekable(), false, &mut found);
    let start = found.iter().position(|token| *token == Token::Word("TEXTS".into())).unwrap() + 2;
    let (mut languages, mut path, mut key) = (BTreeMap::new(), Vec::new(), String::new());
    for at in start..found.len() {
        match &found[at] {
            Token::Sign('{') => path.push(std::mem::take(&mut key)),
            Token::Sign('}') => {
                path.pop();
                if path.is_empty() {
                    break;
                }
            }
            Token::Word(word) => {
                let begins = matches!(found[at - 1], Token::Sign('{' | ','));
                if begins && found[at + 1] == Token::Sign(':') {
                    key = word.clone();
                    if let Some(language) = path.get(1) {
                        let name = path[2..].iter().chain([&key]).cloned().collect::<Vec<_>>().join("/");
                        let (keys, _): &mut (BTreeSet<_>, Vec<_>) = languages.entry(language.clone()).or_default();
                        assert!(keys.insert(name.clone()), "{language}: {name} stands there twice");
                    }
                }
            }
            Token::Text(text) => languages.entry(path[1].clone()).or_default().1.push(text.clone()),
            Token::Sign(_) => {}
        }
    }
    languages
}

fn is_russian(text: &str) -> bool {
    text.chars().any(|char| ('\u{400}'..='\u{4ff}').contains(&char))
}

fn foreign(text: &str) -> Vec<&str> {
    let words = text.split(|char: char| !char.is_ascii_alphabetic());
    words.filter(|word| !word.is_empty() && !LATIN.contains(word)).collect()
}

#[test]
fn the_page_has_every_text_in_both_languages() {
    let languages = languages(include_str!("../../ui/texts.js"));
    assert_eq!(languages.keys().collect::<Vec<_>>(), [ENGLISH, RUSSIAN]);
    let ((english, in_english), (russian, in_russian)) = (&languages[ENGLISH], &languages[RUSSIAN]);
    assert_eq!(english.symmetric_difference(russian).collect::<Vec<_>>(), Vec::<&String>::new());
    assert!(english.len() > 100 && english.contains("why/turn") && english.contains("spans/30"), "{english:?}");
    for text in in_english {
        assert!(!is_russian(text) && text != RUSSIAN, "in the English texts: {text}");
    }
    for text in in_russian {
        assert_eq!(foreign(text), Vec::<&str>::new(), "in the Russian texts: {text}");
    }
}

/// What stands behind each `start`, as long as it is one word.
fn after<'a>(text: &'a str, start: &'a str) -> impl Iterator<Item = String> + 'a {
    let is_part = |char: char| char.is_alphanumeric() || "_$.".contains(char);
    text.match_indices(start)
        .filter(move |(at, _)| !text[..*at].ends_with(is_part))
        .map(move |(at, start)| text[at + start.len()..].chars().take_while(|char| char.is_alphanumeric()).collect())
}

#[test]
fn the_page_asks_for_each_text_and_no_other() {
    let languages = languages(include_str!("../../ui/texts.js"));
    let there: BTreeSet<String> = languages[ENGLISH].0.iter().filter(|key| !key.contains('/')).cloned().collect();
    let page = include_str!("../../ui/index.html");
    let mut asked: BTreeSet<String> = after(page, "data-word=\"").chain(after(page, "data-label=\"")).collect();
    for script in [
        include_str!("../../ui/app.js"),
        include_str!("../../ui/plan.js"),
        include_str!("../../ui/jobs.js"),
        include_str!("../../ui/page.js"),
    ] {
        asked.extend(after(script, "t."));
    }
    assert_eq!(asked.symmetric_difference(&there).collect::<Vec<_>>(), Vec::<&String>::new());
    // In the page itself stand only the names of the languages, each in its own.
    let texts =
        page.split('>').filter_map(|part| part.split('<').next()).map(str::trim).filter(|text| !text.is_empty());
    assert_eq!(texts.collect::<Vec<_>>(), ["Test Queue", "Русский", "English"]);
}

#[test]
fn the_icon_speaks_both_languages() {
    for late in [false, true] {
        for icon in [Icon::Idle, Icon::Running, Icon::Paused] {
            let picture = Picture { icon, waiting: vec![Job { late, ..Job::default() }], ..Picture::default() };
            let (english, russian) = (hint(ENGLISH, &picture), hint(RUSSIAN, &picture));
            assert!(!is_russian(&english), "{english}");
            assert!(is_russian(&russian) && foreign(&russian).is_empty(), "{russian}");
            let says_late = late && icon != Icon::Paused;
            assert_eq!((english.contains("long wait: 1"), russian.contains("долго ждут: 1")), (says_late, says_late));
        }
    }
    let words = |menu: Menu| [menu.open, menu.one_hour, menu.two_hours, menu.until_resumed, menu.resume, menu.quit];
    for (english, russian) in words(menu(ENGLISH)).into_iter().zip(words(menu(RUSSIAN))) {
        assert!(!is_russian(english) && is_russian(russian) && foreign(russian).is_empty(), "{english} {russian}");
    }
}
