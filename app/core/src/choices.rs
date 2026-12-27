//! What the person chooses on the settings page. Each choice is one value in the owner's settings file, and everything else in there
//! stays as it is, byte for byte. While that file is missing or no JSON, the language stands in a small file of the program's own beside
//! it. One that is only held by another program, or that is read-only, is no reason for that: then the choice fails.

use crate::files;
use crate::settings::{self, Language, Settings};
use serde_json::value::RawValue;
use serde_json::{Value, json};
use std::collections::BTreeMap;
use std::fs;
use std::io;
use std::path::{Path, PathBuf};

const LANGUAGE: &str = "language";
const WHILE_PLAYING: &str = "pause_while_playing";

#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Chosen {
    pub language: Language,
    /// None: there is no settings file that says it.
    pub pause_while_playing: Option<bool>,
}

impl From<&Settings> for Chosen {
    fn from(settings: &Settings) -> Self {
        Self { language: settings.language, pause_while_playing: Some(settings.pause_while_playing) }
    }
}

pub enum Choices {
    Files {
        settings: PathBuf,
        own: PathBuf,
    },
    /// For the demo.
    Memory(Chosen),
}

impl Choices {
    pub fn beside(settings: PathBuf) -> Self {
        Self::Files { own: settings.with_file_name("language.json"), settings }
    }

    /// The settings file counts as soon as it is right, whoever wrote it. An error: nobody can tell now.
    pub fn read(&self) -> io::Result<Chosen> {
        Ok(match self {
            Self::Files { settings, own } => match settings::load(settings)? {
                Some((text, _)) => Chosen::from(&Settings::parse(&text)),
                None => Chosen { language: Settings::load(own).language, pause_while_playing: None },
            },
            Self::Memory(chosen) => *chosen,
        })
    }

    pub fn set_language(&mut self, language: Language) -> io::Result<()> {
        match self {
            Self::Files { settings, own } => {
                if change(settings, LANGUAGE, &language.word().into())? {
                    // Not read any more; it only must not come back when the settings file is broken one day.
                    let _ = files::remove(own);
                    return Ok(());
                }
                if let Some(folder) = own.parent() {
                    fs::create_dir_all(folder)?;
                }
                files::replace(own, &format!("{}\n", json!({ LANGUAGE: language.word() })))
            }
            Self::Memory(chosen) => {
                chosen.language = language;
                Ok(())
            }
        }
    }

    /// Without a settings file there is no pause either.
    pub fn set_pause_while_playing(&mut self, on: bool) -> io::Result<()> {
        match self {
            Self::Files { settings, .. } if change(settings, WHILE_PLAYING, &on.into())? => Ok(()),
            Self::Files { .. } => Err(io::ErrorKind::NotFound.into()),
            Self::Memory(chosen) => {
                chosen.pause_while_playing = Some(on);
                Ok(())
            }
        }
    }
}

/// False: there is no settings file, or it is no JSON. The kind `ReadOnlyFilesystem` also stands for one that its owner has made
/// read-only.
fn change(settings: &Path, key: &str, value: &Value) -> io::Result<bool> {
    let Some((text, file)) = settings::load(settings)? else { return Ok(false) };
    let changed = with(&text, file, key, value).ok_or(io::ErrorKind::InvalidData)?;
    if changed != text {
        if fs::metadata(settings)?.permissions().readonly() {
            return Err(io::ErrorKind::ReadOnlyFilesystem.into());
        }
        files::replace(settings, &changed)?;
    }
    Ok(true)
}

/// The same text with this one value changed, or added at the beginning. `file` is what the text says.
fn with(text: &str, mut file: Value, key: &str, value: &Value) -> Option<String> {
    let start = text.find('{')?;
    // The parts of the text itself, so that the place of the old value is known. Of two with the same name the last one counts.
    let parts: BTreeMap<String, &RawValue> = serde_json::from_str(&text[start..]).ok()?;
    let mut changed = text.to_string();
    if let Some(old) = parts.get(key) {
        let at = old.get().as_ptr().addr() - text.as_ptr().addr();
        changed.replace_range(at..at + old.get().len(), &value.to_string());
    } else {
        let inside = &text[start + 1..];
        let space = &inside[..inside.len() - inside.trim_start().len()];
        let comma = if parts.is_empty() { "" } else { "," };
        changed.insert_str(start + 1, &format!("{space}\"{key}\": {value}{comma}"));
    }
    // Nothing but this value may be different, and the file must stay readable.
    file[key] = value.clone();
    (settings::object(&changed)? == file).then_some(changed)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn changed(text: &str) -> Option<String> {
        with(text, settings::object(text)?, LANGUAGE, &"en".into())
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
    fn a_switch_is_no_text() {
        let off = |text: &str| with(text, settings::object(text)?, WHILE_PLAYING, &false.into());
        assert_eq!(off(r#"{"pause_while_playing" : true}"#).as_deref(), Some(r#"{"pause_while_playing" : false}"#));
        assert_eq!(off("{\n  \"a\": 1\n}").as_deref(), Some("{\n  \"pause_while_playing\": false,\n  \"a\": 1\n}"));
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
