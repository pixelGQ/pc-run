//! The chosen language. It is one value in the owner's settings file, and everything else in there stays as it is, byte for byte.
//! While that file is missing or no JSON, the choice stands in a small file of the program's own beside it. One that is only held by
//! another program, or that is read-only, is no reason for that: then the choice fails.

use crate::files;
use crate::settings::{self, Language, Settings};
use serde_json::value::RawValue;
use serde_json::{Value, json};
use std::collections::BTreeMap;
use std::fs;
use std::io;
use std::path::PathBuf;

const KEY: &str = "language";

pub enum LanguageStore {
    Files {
        settings: PathBuf,
        own: PathBuf,
    },
    /// For the demo.
    Memory(Language),
}

impl LanguageStore {
    pub fn beside(settings: PathBuf) -> Self {
        Self::Files { own: settings.with_file_name("language.json"), settings }
    }

    /// The settings file counts as soon as it is right, whoever wrote it. An error: nobody can tell now.
    pub fn read(&self) -> io::Result<Language> {
        Ok(match self {
            Self::Files { settings, own } => match settings::load(settings)? {
                Some((text, _)) => Settings::parse(&text).language,
                None => Settings::load(own).language,
            },
            Self::Memory(language) => *language,
        })
    }

    /// The kind `ReadOnlyFilesystem` also stands for a settings file that its owner has made read-only.
    pub fn write(&mut self, language: Language) -> io::Result<()> {
        match self {
            Self::Files { settings, own } => match settings::load(settings)? {
                Some((text, file)) => {
                    let changed = with_language(&text, file, language).ok_or(io::ErrorKind::InvalidData)?;
                    if changed != text {
                        if fs::metadata(&*settings)?.permissions().readonly() {
                            return Err(io::ErrorKind::ReadOnlyFilesystem.into());
                        }
                        files::replace(settings, &changed)?;
                    }
                    // Not read any more; it only must not come back when the settings file is broken one day.
                    let _ = files::remove(own);
                    Ok(())
                }
                None => {
                    if let Some(folder) = own.parent() {
                        fs::create_dir_all(folder)?;
                    }
                    files::replace(own, &format!("{}\n", json!({ KEY: language.word() })))
                }
            },
            Self::Memory(kept) => {
                *kept = language;
                Ok(())
            }
        }
    }
}

/// The same text with this one value changed, or added at the beginning. `file` is what the text says.
fn with_language(text: &str, mut file: Value, language: Language) -> Option<String> {
    let word = format!("\"{}\"", language.word());
    let start = text.find('{')?;
    // The parts of the text itself, so that the place of the old value is known. Of two with the same name the last one counts.
    let parts: BTreeMap<String, &RawValue> = serde_json::from_str(&text[start..]).ok()?;
    let mut changed = text.to_string();
    if let Some(old) = parts.get(KEY) {
        let at = old.get().as_ptr().addr() - text.as_ptr().addr();
        changed.replace_range(at..at + old.get().len(), &word);
    } else {
        let inside = &text[start + 1..];
        let space = &inside[..inside.len() - inside.trim_start().len()];
        let comma = if parts.is_empty() { "" } else { "," };
        changed.insert_str(start + 1, &format!("{space}\"{KEY}\": {word}{comma}"));
    }
    // Nothing but this value may be different, and the file must stay readable.
    file[KEY] = language.word().into();
    (settings::object(&changed)? == file).then_some(changed)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn changed(text: &str) -> Option<String> {
        with_language(text, settings::object(text)?, Language::English)
    }

    #[test]
    fn only_the_one_value_changes() {
        for (before, after) in [
            (r#"{"language":"auto"}"#, r#"{"language":"en"}"#),
            (
                "\u{feff}{\r\n\t\"projects\" : [ ],\r\n  \"language\"  :\t\"ru\"  ,\"own\":{\"language\":\"ru\"} }\r\n\r\n",
                "\u{feff}{\r\n\t\"projects\" : [ ],\r\n  \"language\"  :\t\"en\"  ,\"own\":{\"language\":\"ru\"} }\r\n\r\n",
            ),
            // Wrong values are values too.
            (r#"{"a":1e2,"language":[1, {"b":"}"}],"z":1.0}"#, r#"{"a":1e2,"language":"en","z":1.0}"#),
            (r#"{"language":null}"#, r#"{"language":"en"}"#),
            // The last of two counts, and a name can be written in another way.
            (r#"{"language":"ru","language":"ru"}"#, r#"{"language":"ru","language":"en"}"#),
            (r#"{"l\u0061nguage":"ru"}"#, r#"{"l\u0061nguage":"en"}"#),
            // It was not there.
            ("{}", r#"{"language": "en"}"#),
            ("{ }", r#"{ "language": "en" }"#),
            (
                "{\n  \"note\": \"Имя \\\"language\\\": {\",\n  \"unknown\": 7\n}\n",
                "{\n  \"language\": \"en\",\n  \"note\": \"Имя \\\"language\\\": {\",\n  \"unknown\": 7\n}\n",
            ),
        ] {
            assert_eq!(changed(before).as_deref(), Some(after));
            assert_eq!(changed(after).as_deref(), Some(after));
        }
    }

    #[test]
    fn what_cannot_be_read_is_not_touched() {
        for broken in
            ["", "{", "[]", "\"language\"", "{\"language\":\"ru\",}", "{// mine\n\"language\":\"ru\"}", "{} {}"]
        {
            assert_eq!(changed(broken), None, "{broken}");
        }
        // A file of the greatest size would be too long to be read afterwards.
        let full = format!("{{\"a\":\"{}\"}}", "x".repeat(settings::MAX_BYTES as usize - 8));
        assert!(settings::object(&full).is_some() && changed(&full).is_none());
    }
}
