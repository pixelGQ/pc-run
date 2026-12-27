//! The pause file: while it is valid, nobody starts a test on this PC.
//! `{"protocol":1,"since":"2026-01-31T10:00:00Z","until":"2026-01-31T11:00:00Z" or null,"stop":false}`

use crate::{Seconds, files, utc};
use serde::Serialize;
use serde_json::Value;
use std::fs::{self, File};
use std::io::{self, Read};
use std::path::{Path, PathBuf};

const MAX_BYTES: u64 = 4096;
/// Whoever reads the file counts at most this from the beginning of a pause.
pub const LONGEST: Seconds = 12 * 60 * 60;

#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct Pause {
    pub since: Seconds,
    /// None: until somebody gives the PC back.
    pub until: Option<Seconds>,
    /// Running jobs are stopped at once instead of being waited for.
    pub stop: bool,
}

impl Pause {
    pub fn new(now: Seconds, minutes: Option<u32>, stop: bool) -> Self {
        Self { since: now, until: minutes.map(|minutes| now + Seconds::from(minutes) * 60), stop }
    }

    /// The same pause with another end. A late one moves the beginning, or its readers would not wait for it.
    pub fn ending(&self, until: Seconds) -> Self {
        Self { since: self.since.max(until - LONGEST), until: Some(until), ..self.clone() }
    }

    /// Read as those read it who start tests: an editor's byte order mark is allowed, and `stop` may be missing.
    pub fn parse(text: &str) -> Option<Self> {
        let file: Value = serde_json::from_str(text.trim_start_matches('\u{feff}')).ok()?;
        if file.get("protocol")?.as_u64()? != 1 {
            return None;
        }
        let since = utc::parse(file.get("since")?.as_str()?)?;
        let until = match file.get("until")? {
            Value::Null => None,
            value => Some(utc::parse(value.as_str()?)?),
        };
        let stop = file.get("stop") == Some(&Value::Bool(true));
        until.is_none_or(|until| until > since).then_some(Self { since, until, stop })
    }

    /// When it is over for everybody who reads it.
    pub fn end(&self) -> Seconds {
        self.until.unwrap_or(Seconds::MAX).min(self.since + LONGEST)
    }

    fn to_text(&self) -> io::Result<String> {
        /// The keys in the order of the agreement, which is easier to read for people.
        #[derive(Serialize)]
        struct File {
            protocol: u8,
            since: String,
            until: Option<String>,
            stop: bool,
        }
        let until = self.until.map(utc::format).transpose()?;
        let file = File { protocol: 1, since: utc::format(self.since)?, until, stop: self.stop };
        serde_json::to_string(&file).map_err(io::Error::other)
    }
}

/// Where the pause lives: in the file that those who start tests read, or in memory for the demo.
pub enum PauseStore {
    File(PathBuf),
    Memory(Option<Pause>),
}

impl PauseStore {
    pub fn read(&self, now: Seconds) -> Option<Pause> {
        self.look(now).unwrap_or_default()
    }

    /// An error: nobody can tell now, as another program holds the file.
    pub fn look(&self, now: Seconds) -> io::Result<Option<Pause>> {
        let pause = match self {
            Self::File(path) => read_file(path)?,
            Self::Memory(pause) => pause.clone(),
        };
        Ok(pause.filter(|pause| now < pause.end()))
    }

    pub fn write(&mut self, pause: &Pause) -> io::Result<()> {
        match self {
            // The folder is not created: without it nobody would read the file.
            Self::File(path) => files::replace(path, &pause.to_text()?),
            Self::Memory(kept) => {
                *kept = Some(pause.clone());
                Ok(())
            }
        }
    }

    pub fn remove(&mut self) -> io::Result<()> {
        match self {
            Self::File(path) => files::remove(path),
            Self::Memory(kept) => {
                *kept = None;
                Ok(())
            }
        }
    }
}

/// Opened so that others may read, write and delete it meanwhile, which is what the standard library asks Windows for.
fn read_file(path: &Path) -> io::Result<Option<Pause>> {
    match fs::symlink_metadata(path) {
        Ok(found) if found.is_file() => {}
        Err(error) if error.kind() != io::ErrorKind::NotFound => return Err(error),
        _ => return Ok(None),
    }
    let mut bytes = Vec::new();
    File::open(path)?.take(MAX_BYTES + 1).read_to_end(&mut bytes)?;
    let text = String::from_utf8(bytes).ok().filter(|text| text.len() as u64 <= MAX_BYTES);
    Ok(text.and_then(|text| Pause::parse(&text)))
}
