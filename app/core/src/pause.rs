//! The pause file: while it is valid, nobody starts a test on this PC.
//! `{"protocol":1,"since":"2026-01-31T10:00:00Z","until":"2026-01-31T11:00:00Z" or null,"stop":false}`

use crate::{Seconds, utc};
use serde::Serialize;
use serde_json::Value;
use std::fs::{self, File, OpenOptions};
use std::io::{self, Read, Write};
use std::path::{Path, PathBuf};

const MAX_BYTES: u64 = 4096;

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

    /// Anything but a whole and valid file is no pause.
    pub fn parse(text: &str) -> Option<Self> {
        let file: Value = serde_json::from_str(text).ok()?;
        if file.get("protocol")?.as_u64()? != 1 {
            return None;
        }
        let since = utc::parse(file.get("since")?.as_str()?)?;
        let until = match file.get("until")? {
            Value::Null => None,
            value => Some(utc::parse(value.as_str()?)?),
        };
        let stop = file.get("stop")?.as_bool()?;
        until.is_none_or(|until| until > since).then_some(Self { since, until, stop })
    }

    pub fn holds(&self, now: Seconds) -> bool {
        self.until.is_none_or(|until| now < until)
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
        let pause = match self {
            Self::File(path) => read_file(path),
            Self::Memory(pause) => pause.clone(),
        };
        pause.filter(|pause| pause.holds(now))
    }

    pub fn write(&mut self, pause: &Pause) -> io::Result<()> {
        match self {
            Self::File(path) => write_file(path, pause),
            Self::Memory(kept) => {
                *kept = Some(pause.clone());
                Ok(())
            }
        }
    }

    pub fn remove(&mut self) -> io::Result<()> {
        match self {
            Self::File(path) => remove_file(path),
            Self::Memory(kept) => {
                *kept = None;
                Ok(())
            }
        }
    }
}

/// Opened so that others may read, write and delete it meanwhile, which is what the standard library asks Windows for.
fn read_file(path: &Path) -> Option<Pause> {
    if !fs::symlink_metadata(path).ok()?.is_file() {
        return None;
    }
    let mut text = String::new();
    let size = File::open(path).ok()?.take(MAX_BYTES + 1).read_to_string(&mut text).ok()?;
    (size as u64 <= MAX_BYTES).then(|| Pause::parse(&text))?
}

/// Whole or not at all: written beside the place, brought to the disk, then moved over it.
/// The folder is not created: without it nobody would read the file.
fn write_file(path: &Path, pause: &Pause) -> io::Result<()> {
    only_a_file(path)?;
    let mut name = path.file_name().ok_or(io::ErrorKind::InvalidInput)?.to_os_string();
    name.push(format!(".{}.new", std::process::id()));
    let beside = path.with_file_name(name);
    let written = write_new(&beside, &pause.to_text()?).and_then(|()| fs::rename(&beside, path));
    if written.is_err() {
        let _ = fs::remove_file(&beside);
    }
    written
}

fn write_new(path: &Path, text: &str) -> io::Result<()> {
    // Left over from a program with the same number that was killed in between.
    if fs::symlink_metadata(path).is_ok() {
        fs::remove_file(path)?;
    }
    let mut file = OpenOptions::new().write(true).create_new(true).open(path)?;
    file.write_all(text.as_bytes())?;
    file.sync_all()
}

fn remove_file(path: &Path) -> io::Result<()> {
    only_a_file(path)?;
    match fs::remove_file(path) {
        Err(error) if error.kind() == io::ErrorKind::NotFound => Ok(()),
        result => result,
    }
}

/// A folder or a link in this place is somebody's mistake; it is left alone.
fn only_a_file(path: &Path) -> io::Result<()> {
    match fs::symlink_metadata(path) {
        Ok(found) if !found.is_file() => {
            Err(io::Error::other("the place of the pause file is taken by something else"))
        }
        Err(error) if error.kind() != io::ErrorKind::NotFound => Err(error),
        _ => Ok(()),
    }
}
