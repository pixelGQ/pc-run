//! A folder with one file for each job, written by any script. The format is in `docs/status-files.md`.
//! The files are only read, at most `MAX_FILES` of them and `MAX_BYTES` of each.

use super::{Answer, DETAIL, Ended, Facts, Job, MAX_JOBS, Outcome, REMEMBERED, Share, Source, TITLE};
use crate::settings::MAX_MB;
use crate::{Seconds, text, utc};
use serde_json::Value;
use std::collections::BTreeMap;
use std::fs::{self, File};
use std::io::{self, Read};
use std::path::{Path, PathBuf};
use std::time::UNIX_EPOCH;

/// The writer touches the file of an open job every 30 seconds; after three missed times the job is lost.
const LOST_AFTER: Seconds = 90;
const MAX_FILES: usize = 1000;
const MAX_BYTES: u64 = 16 * 1024;

pub struct StatusFolder {
    folder: PathBuf,
    /// What each file said when it could last be read.
    known: BTreeMap<String, Report>,
}

#[derive(Clone, Debug, PartialEq)]
struct Report {
    project: String,
    title: String,
    detail: String,
    state: State,
    since: Seconds,
    ended: Option<Seconds>,
    memory_mb: Option<u32>,
    expected: Option<u32>,
}

#[derive(Clone, Copy, Debug, PartialEq)]
enum State {
    Waiting,
    Running,
    Over(Outcome),
}

impl StatusFolder {
    pub fn new(folder: PathBuf) -> Self {
        Self { folder, known: BTreeMap::new() }
    }
}

impl Source for StatusFolder {
    fn read(&mut self, now: Seconds) -> Facts {
        let Ok(files) = list(&self.folder) else { return Facts::only(Answer::Failed) };
        let mut facts = Facts::only(Answer::On);
        let mut before = std::mem::take(&mut self.known);
        for (id, touched) in files {
            let path = self.folder.join(format!("{id}.json"));
            // A file that is being written just now, or held by somebody: what it said before still counts.
            let Some(report) = read(&path).ok().and_then(|text| parse(&text)).or_else(|| before.remove(&id)) else {
                facts.unread += 1;
                continue;
            };
            sort_in(&mut facts, &id, &report, touched, now);
            self.known.insert(id, report);
        }
        facts.running.sort_by_key(|job| job.since);
        facts.waiting.sort_by_key(|job| job.since);
        facts.running.truncate(MAX_JOBS);
        facts.waiting.truncate(MAX_JOBS);
        facts.ended.sort_by_key(|job| std::cmp::Reverse(job.at));
        facts.ended.truncate(MAX_JOBS);
        facts
    }
}

fn sort_in(facts: &mut Facts, id: &str, report: &Report, touched: Seconds, now: Seconds) {
    let Report { project, title, detail, state, since, ended, memory_mb, expected } = report.clone();
    let id = id.to_string();
    let mut over = |id, project, title, detail, at: Seconds, result| {
        if now - at < REMEMBERED {
            // `since` is the arrival of one that never ran, but the file does not say so any more.
            let started = (result != Outcome::Lost).then_some(since.min(at));
            let at = at.min(now);
            facts.ended.push(Ended { id, project, title, detail, at, result, started, ..Ended::default() });
        }
    };
    match state {
        State::Over(result) => over(id, project, title, detail, ended.unwrap_or(touched), result),
        _ if now - touched > LOST_AFTER => over(id, project, title, detail, touched, Outcome::Lost),
        State::Waiting | State::Running => {
            if state == State::Running
                && let Some(mb) = memory_mb
            {
                facts.holds.push(Share { project: project.clone(), mb: mb.into() });
            }
            let (since, mb) = (Some(since.min(now)), memory_mb.map(u64::from));
            let job = Job { id, project, title, detail, since, expected, mb, ..Job::default() };
            if state == State::Running { facts.running.push(job) } else { facts.waiting.push(job) }
        }
    }
}

/// Names without their ending and times of the last change, the latest first. Folders, links and anything whose name
/// is not a plain `<id>.json` are passed over, so a file that is still being written under another name is not seen.
fn list(folder: &Path) -> io::Result<Vec<(String, Seconds)>> {
    let mut files: Vec<(String, Seconds)> = fs::read_dir(folder)?
        .filter_map(Result::ok)
        .filter_map(|entry| {
            let id = id(entry.file_name().to_str()?)?;
            // Asked by name: what the folder's list says about the time can be old on Windows while the file is open.
            let found = fs::symlink_metadata(entry.path()).ok().filter(|found| found.is_file())?;
            let touched = found.modified().ok()?.duration_since(UNIX_EPOCH).ok()?.as_secs();
            Some((id, touched as Seconds))
        })
        .take(MAX_FILES * 10)
        .collect();
    files.sort_by(|a, b| b.1.cmp(&a.1).then_with(|| a.0.cmp(&b.0)));
    files.truncate(MAX_FILES);
    Ok(files)
}

fn id(name: &str) -> Option<String> {
    let id = name.strip_suffix(".json")?;
    let plain = id.bytes().all(|byte| byte.is_ascii_alphanumeric() || b"._-".contains(&byte));
    (plain && (1..=100).contains(&id.len()) && !id.starts_with('.')).then(|| id.into())
}

fn read(path: &Path) -> io::Result<String> {
    let mut text = String::new();
    let size = File::open(path)?.take(MAX_BYTES + 1).read_to_string(&mut text)?;
    if size as u64 > MAX_BYTES {
        return Err(io::ErrorKind::FileTooLarge.into());
    }
    Ok(text)
}

/// None when something that must be there is missing or wrong. A wrong extra is as good as none.
fn parse(text: &str) -> Option<Report> {
    let file: Value = serde_json::from_str(text.trim_start_matches('\u{feff}')).ok()?;
    if file.get("protocol")?.as_u64()? != 1 {
        return None;
    }
    let state = match file.get("state")?.as_str()? {
        "waiting" => State::Waiting,
        "running" => State::Running,
        "passed" => State::Over(Outcome::Passed),
        "failed" => State::Over(Outcome::Failed),
        "stopped" => State::Over(Outcome::Stopped),
        _ => return None,
    };
    let number = |name: &str, most: u32| {
        let number: u32 = file.get(name)?.as_u64()?.try_into().ok()?;
        (1..=most).contains(&number).then_some(number)
    };
    Some(Report {
        project: text::key(file.get("project")?.as_str()?)?,
        title: Some(text::clean(file.get("title")?.as_str()?, TITLE)).filter(|title| !title.is_empty())?,
        detail: file
            .get("detail")
            .and_then(Value::as_str)
            .map(|detail| text::clean(detail, DETAIL))
            .unwrap_or_default(),
        state,
        since: utc::parse(file.get("since")?.as_str()?)?,
        ended: file.get("ended").and_then(Value::as_str).and_then(utc::parse),
        memory_mb: number("memory_mb", MAX_MB),
        expected: number("expected_s", 30 * 24 * 3600),
    })
}
