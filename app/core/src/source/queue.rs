//! The shared queue: a folder in which the names, times and open handles of files are the whole state.
//! The protocol is in `docs/queue-folder.md`. Here the folder is only looked at: nothing is written, no handle is kept,
//! and every file is opened so that others may read, write and delete it meanwhile.

use super::{Answer, Facts, Job, MAX_JOBS, Share, Source};
use crate::Seconds;
use crate::settings::MAX_MB;
use queue_engine::ticket::Kind;
use std::collections::BTreeMap;
use std::fs::{self, File, Metadata};
use std::io::{self, ErrorKind, Read};
use std::path::{Path, PathBuf};
use std::time::{SystemTime, UNIX_EPOCH};

/// A waiting job asks again every few seconds; its ticket counts for so long after the last question.
const ALIVE: Seconds = 60;
/// A file with a higher number is nobody's: such a number would stop the counting.
const TOP: u64 = 9_000_000_000;
/// The id of the machine that a job started, the only content that is looked at.
const MACHINE_ID: usize = 36;
const MAX_FILES: usize = 5000;
/// Whoever takes a turn under this name gets the whole PC.
const ALONE: &str = "alone";

pub struct QueueFolder {
    folder: PathBuf,
}

/// What a folder's file tells without its content.
#[derive(Clone, Debug, PartialEq)]
pub struct Seen {
    pub name: String,
    pub created: Seconds,
    pub written: Seconds,
    pub holder: Holder,
}

/// Who stands behind the file of a run. Files of other kinds are not asked and count as `Job`.
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Holder {
    /// The job lives: it keeps its file open and refuses everybody.
    Job,
    /// The job is dead, the machine it started may still be on.
    Machine,
    Nobody,
}

impl QueueFolder {
    pub fn new(folder: PathBuf) -> Self {
        Self { folder }
    }
}

impl Source for QueueFolder {
    fn read(&mut self, now: Seconds) -> Facts {
        look(&self.folder).map_or(Facts::only(Answer::Failed), |files| facts(&files, now))
    }
}

/// A name of the queue, taken apart.
#[derive(Debug, PartialEq)]
enum Name<'a> {
    Ticket {
        number: u64,
        project: &'a str,
        mb: u32,
        threads: u32,
        job: &'a str,
        note: &'a str,
    },
    Run {
        project: &'a str,
        mb: u32,
        threads: u32,
        minutes: u32,
        job: &'a str,
        note: &'a str,
    },
    /// Somebody wants this job to end.
    Cancel {
        job: &'a str,
    },
    Served {
        project: &'a str,
        number: u64,
    },
}

impl<'a> Name<'a> {
    /// None for the queue's own marks and for everything that is not exactly of the agreed form.
    fn parse(name: &'a str) -> Option<Self> {
        let mut parts = name.split('.');
        let kind = parts.next()?;
        let parts: Vec<&str> = parts.take(8).collect();
        match (kind, &parts[..]) {
            ("wait", [number, project, mb, threads, passed, job, note]) => {
                digits(passed, 1..=1)?;
                let (mb, threads) = (digits(mb, 1..=6)? as u32, digits(threads, 1..=3)? as u32);
                let number = turn(number)?;
                Some(Self::Ticket { number, project: letters(project)?, mb, threads, job: id(job)?, note: text(note)? })
            }
            ("run", [project, mb, threads, minutes, job, note]) => {
                let (mb, threads) = (digits(mb, 1..=6)? as u32, digits(threads, 1..=3)? as u32);
                let minutes = digits(minutes, 1..=3)? as u32;
                Some(Self::Run { project: letters(project)?, mb, threads, minutes, job: id(job)?, note: text(note)? })
            }
            ("cancel", [job]) => Some(Self::Cancel { job: id(job)? }),
            ("served", [project, number]) => Some(Self::Served { project: letters(project)?, number: turn(number)? }),
            _ => None,
        }
    }
}

fn digits(part: &str, length: std::ops::RangeInclusive<usize>) -> Option<u64> {
    (length.contains(&part.len()) && part.bytes().all(|byte| byte.is_ascii_digit())).then(|| part.parse().ok())?
}

fn turn(part: &str) -> Option<u64> {
    digits(part, 10..=10).filter(|number| *number <= TOP)
}

fn letters(part: &str) -> Option<&str> {
    ((1..=40).contains(&part.len()) && part.bytes().all(|byte| byte.is_ascii_lowercase())).then_some(part)
}

fn id(part: &str) -> Option<&str> {
    let hex = |byte: u8| matches!(byte, b'0'..=b'9' | b'a'..=b'f');
    (part.len() == 32 && part.bytes().all(hex)).then_some(part)
}

/// The note of a job; a lone `-` stands for none.
fn text(part: &str) -> Option<&str> {
    let plain = |byte: u8| matches!(byte, b'0'..=b'9' | b'a'..=b'z' | b'-');
    let fits = (1..=40).contains(&part.len()) && part.bytes().all(plain);
    fits.then_some(if part == "-" { "" } else { part })
}

/// The jobs behind the files, the waiting ones in the order in which the queue lets them start.
pub fn facts(files: &[Seen], now: Seconds) -> Facts {
    let mut facts = Facts::only(Answer::On);
    let mut tickets = Vec::new();
    let mut served: BTreeMap<&str, u64> = BTreeMap::new();
    let entry = |project: &str, mb: u32, threads: u32, job: &str, note: &str, created: Seconds| Job {
        id: job.into(),
        project: project.into(),
        detail: note.into(),
        since: Some(created.min(now)),
        kind: if project == ALONE { Kind::Booking } else { Kind::Check },
        mb: Some(mb.into()),
        processors: Some(threads.into()),
        ..Job::default()
    };
    for Seen { name, created, written, holder } in files {
        match Name::parse(name) {
            Some(Name::Run { project, mb, threads, minutes, job, note }) => {
                let limit = 60 * minutes;
                let on = match holder {
                    Holder::Job => true,
                    // Its machine counts until its longest time is over.
                    Holder::Machine => now - created < limit.into(),
                    Holder::Nobody => false,
                };
                if on {
                    facts.holds.push(Share { project: project.into(), mb: mb.min(MAX_MB).into() });
                    let dead = *holder == Holder::Machine;
                    let job = entry(project, mb, threads, job, note, *created);
                    facts.running.push(Job { limit: Some(limit), dead, ..job });
                }
            }
            Some(Name::Ticket { number, project, mb, threads, job, note }) if (now - written).abs() < ALIVE => {
                tickets.push((number, entry(project, mb, threads, job, note, *created)));
            }
            Some(Name::Served { project, number }) => {
                let last = served.entry(project).or_default();
                *last = number.max(*last);
            }
            Some(Name::Cancel { job }) => facts.stopped.push(job.into()),
            _ => {}
        }
    }
    // A job that has just got its turn can still have its ticket.
    tickets.retain(|(_, job)| facts.running.iter().all(|run| run.id != job.id));
    // The project whose last start is longest ago, inside it the oldest number. Clocks do not decide.
    tickets.sort_by_key(|(number, job)| (served.get(&*job.project).copied().unwrap_or_default(), *number));
    facts.waiting = tickets.into_iter().map(|(_, job)| job).take(MAX_JOBS).collect();
    facts.running.sort_by_key(|job| job.since);
    facts.running.truncate(MAX_JOBS);
    facts
}

/// The files that count. One that vanishes between the list and the second look is over.
fn look(folder: &Path) -> io::Result<Vec<Seen>> {
    let files = fs::read_dir(folder)?.filter_map(Result::ok).filter_map(|entry| {
        let name = entry.file_name().into_string().ok()?;
        let kind = Name::parse(&name)?;
        // Asked by name: what the folder's list says about the times can be old on Windows while the file is open.
        let found = fs::symlink_metadata(entry.path()).ok().filter(Metadata::is_file)?;
        let holder = if matches!(kind, Name::Run { .. }) { holder(&entry.path())? } else { Holder::Job };
        // Not every file system knows when a file was made; those of Windows do.
        let (created, written) = (seconds(found.created().or(found.modified()))?, seconds(found.modified())?);
        Some(Seen { name, created, written, holder })
    });
    Ok(files.take(MAX_FILES).collect())
}

fn seconds(time: io::Result<SystemTime>) -> Option<Seconds> {
    Some(time.ok()?.duration_since(UNIX_EPOCH).ok()?.as_secs() as Seconds)
}

/// None: the file has gone. The standard library asks Windows to share reading, writing and deleting, so only the job's
/// own handle refuses. Any other trouble is that of a moment, such as a file that is just being deleted.
fn holder(path: &Path) -> Option<Holder> {
    let mut content = Vec::new();
    match File::open(path).and_then(|file| file.take(MACHINE_ID as u64).read_to_end(&mut content)) {
        Ok(MACHINE_ID) => Some(Holder::Machine),
        Ok(_) => Some(Holder::Nobody),
        Err(error) if error.kind() == ErrorKind::NotFound => None,
        Err(_) => Some(Holder::Job),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const JOB: &str = "0123456789abcdef0123456789abcdef";

    #[test]
    fn names_are_taken_apart() {
        assert_eq!(
            Name::parse(&format!("wait.0000000012.shop.5120.8.0.{JOB}.pull-request-7")),
            Some(Name::Ticket { number: 12, project: "shop", mb: 5120, threads: 8, job: JOB, note: "pull-request-7" })
        );
        assert_eq!(
            Name::parse(&format!("run.shop.5120.8.7.{JOB}.-")),
            Some(Name::Run { project: "shop", mb: 5120, threads: 8, minutes: 7, job: JOB, note: "" })
        );
        assert_eq!(Name::parse(&format!("cancel.{JOB}")), Some(Name::Cancel { job: JOB }));
        assert_eq!(Name::parse("served.shop.0000000130"), Some(Name::Served { project: "shop", number: 130 }));
    }

    #[test]
    fn everything_else_is_passed_over() {
        let long = "n".repeat(41);
        for name in [
            "end".into(),
            "gate".into(),
            "start".into(),
            "together".into(),
            "memory-wanted".into(),
            String::new(),
            "run".into(),
            "wait.".into(),
            "cancel".into(),
            format!("cancel.{JOB}.x"),
            format!("wait.12.shop.5120.8.0.{JOB}.-"),
            format!("wait.9000000001.shop.5120.8.0.{JOB}.-"),
            format!("wait.0000000012.shop.5120.8.10.{JOB}.-"),
            format!("wait.0000000012.shop.5120.8.0.{JOB}.-.x"),
            format!("Wait.0000000012.shop.5120.8.0.{JOB}.-"),
            format!("run.Shop.5120.8.7.{JOB}.-"),
            format!("run..5120.8.7.{JOB}.-"),
            format!("run.shop.+512.8.7.{JOB}.-"),
            format!("run.shop.5120000.8.7.{JOB}.-"),
            format!("run.shop.5120.8.1000.{JOB}.-"),
            format!("run.shop.5120.8.7.{}.-", JOB.to_uppercase()),
            format!("run.shop.5120.8.7.{}.-", &JOB[1..]),
            format!("run.shop.5120.8.7.{JOB}."),
            format!("run.shop.5120.8.7.{JOB}.{long}"),
            format!("run.shop.5120.8.7.{JOB}.<b>"),
            format!("run.shop.5120.8.7.{JOB}.ы"),
            format!("run.shop.٥.8.7.{JOB}.-"),
            format!("{long}.shop.0000000001"),
            "served.shop.9999999999".into(),
        ] {
            assert_eq!(Name::parse(&name), None, "{name}");
        }
        assert!(Name::parse("served.shop.9000000000").is_some());
    }
}
