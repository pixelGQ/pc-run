//! The history on disk: one file of lines for each day, `2026-01-31.jsonl`, in a folder of its own.
//! It never grows beyond its limits: old days go by their date, and a day that is full takes no more lines.

use crate::history::Line;
use std::fs::{self, File, OpenOptions};
use std::io::{self, BufRead, BufReader, Read, Seek, SeekFrom, Write};
use std::path::{Path, PathBuf};

const END: &str = ".jsonl";
/// Longer lines are nobody's.
const MAX_LINE: usize = 4096;
/// So many old days go when a new one begins. More than one, to catch up; few, because a wrong clock makes all days old.
const GO_AT_A_TIME: usize = 2;

pub struct Journal {
    folder: PathBuf,
    days: usize,
    day_bytes: u64,
}

impl Journal {
    /// So many days, and so many bytes for each of them.
    pub fn new(folder: PathBuf, days: usize, day_bytes: u64) -> Self {
        Self { folder, days, day_bytes }
    }

    pub fn folder(&self) -> &Path {
        &self.folder
    }

    /// `day` is `2026-01-31`. True when all lines are written: none is when the day is full.
    pub fn add(&self, day: &str, lines: &[Line]) -> io::Result<bool> {
        if lines.is_empty() {
            return Ok(true);
        }
        let name = is_day(day).then(|| format!("{day}{END}")).ok_or(io::ErrorKind::InvalidInput)?;
        fs::create_dir_all(&self.folder)?;
        let path = self.folder.join(name);
        let is_new = !path.exists();
        let mut text = String::new();
        for line in lines {
            text.push_str(&serde_json::to_string(line)?);
            text.push('\n');
        }
        let mut file = OpenOptions::new().read(true).append(true).create(true).open(path)?;
        let size = file.metadata()?.len();
        if size + text.len() as u64 > self.day_bytes {
            return Ok(false);
        }
        // The PC went off in the middle of a line: only that one is lost.
        if size > 0 {
            let mut last = [0];
            file.seek(SeekFrom::End(-1))?;
            file.read_exact(&mut last)?;
            if last != *b"\n" {
                text.insert(0, '\n');
            }
        }
        file.write_all(text.as_bytes())?;
        if is_new {
            self.forget_old_days(day);
        }
        Ok(true)
    }

    /// The lines of a day in their order. What is no line of a journal is passed over.
    pub fn read(&self, day: &str) -> Vec<Line> {
        let Ok(file) = File::open(self.folder.join(format!("{day}{END}"))) else { return Vec::new() };
        // Not `lines`: one broken letter would end it.
        let lines = BufReader::new(file.take(self.day_bytes)).split(b'\n').map_while(Result::ok);
        lines.filter(|line| line.len() <= MAX_LINE).filter_map(|line| serde_json::from_slice(&line).ok()).collect()
    }

    /// The days that are there, the oldest first. Other files in the folder are not ours.
    pub fn days(&self) -> io::Result<Vec<String>> {
        let names = fs::read_dir(&self.folder)?.filter_map(|entry| entry.ok()?.file_name().into_string().ok());
        let mut days: Vec<String> =
            names.filter_map(|name| name.strip_suffix(END).filter(|day| is_day(day)).map(String::from)).collect();
        days.sort();
        Ok(days)
    }

    /// One that cannot go now, because somebody reads it or it is no file, gets its next chance tomorrow.
    fn forget_old_days(&self, today: &str) {
        let kept = i64::try_from(self.days).unwrap_or(i64::MAX);
        let is_old = |day: &String| number(today) - number(day) >= kept;
        let days = self.days().unwrap_or_default();
        let went = |day: &&String| fs::remove_file(self.folder.join(format!("{day}{END}"))).is_ok();
        days.iter().filter(|day| is_old(day)).filter(went).take(GO_AT_A_TIME).for_each(drop);
    }
}

/// Counts the days: `2026-02-01` is one more than `2026-01-31`. The year begins in March, so that a leap day is its last.
fn number(day: &str) -> i64 {
    let part = |from: usize, to: usize| day[from..to].parse::<i64>().unwrap_or(0);
    let (year, month, day) = (part(0, 4), part(5, 7), part(8, 10));
    let (year, month) = if month > 2 { (year, month - 3) } else { (year - 1, month + 9) };
    365 * year + year.div_euclid(4) - year.div_euclid(100) + year.div_euclid(400) + (153 * month + 2) / 5 + day
}

fn is_day(text: &str) -> bool {
    text.len() == 10
        && text.bytes().enumerate().all(
            |(place, byte)| {
                if place == 4 || place == 7 { byte == b'-' } else { byte.is_ascii_digit() }
            },
        )
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::history::{Moment, Record};

    struct Folder(PathBuf);

    impl Folder {
        fn new(name: &str) -> Self {
            let path = std::env::temp_dir().join(format!("queue-engine-{}-{name}", std::process::id()));
            let _ = fs::remove_dir_all(&path);
            Self(path)
        }
    }

    impl Drop for Folder {
        fn drop(&mut self) {
            let _ = fs::remove_dir_all(&self.0);
        }
    }

    fn at(at: i64) -> Line {
        Line::Pc(Moment { at, ..Moment::default() })
    }

    #[test]
    fn what_was_written_is_read() {
        let folder = Folder::new("read");
        let journal = Journal::new(folder.0.join("deep"), 3, 10_000);
        assert!(journal.read("2026-01-31").is_empty());
        let job = Line::Job(Record { project: "a\nb".into(), ..Record::default() });
        assert!(journal.add("2026-01-31", &[at(1), job.clone()]).unwrap());
        assert!(journal.add("2026-01-31", &[at(2)]).unwrap());
        assert_eq!(journal.read("2026-01-31"), [at(1), job, at(2)]);
        assert!(journal.add("..\\2026", &[at(1)]).is_err());
    }

    #[test]
    fn a_torn_line_costs_only_itself() {
        let folder = Folder::new("torn");
        let journal = Journal::new(folder.0.clone(), 3, 10_000);
        journal.add("2026-01-31", &[at(1)]).unwrap();
        let path = folder.0.join("2026-01-31.jsonl");
        let mut file = OpenOptions::new().append(true).open(&path).unwrap();
        file.write_all(b"{\"job\":{\"proj\xff").unwrap();
        drop(file);
        journal.add("2026-01-31", &[at(2)]).unwrap();
        assert_eq!(journal.read("2026-01-31"), [at(1), at(2)]);
    }

    #[test]
    fn it_stays_within_its_limits() {
        let folder = Folder::new("limits");
        let journal = Journal::new(folder.0.clone(), 3, 200);
        let mut kept = 0;
        while journal.add("2026-01-01", &[at(kept)]).unwrap() {
            kept += 1;
            assert!(kept < 100);
        }
        assert!(fs::metadata(folder.0.join("2026-01-01.jsonl")).unwrap().len() <= 200);
        assert_eq!(journal.read("2026-01-01").len() as i64, kept);
        fs::write(folder.0.join("notes.txt"), "mine").unwrap();
        for day in 2..=6 {
            journal.add(&format!("2026-01-{day:02}"), &[at(0)]).unwrap();
        }
        assert_eq!(journal.days().unwrap(), ["2026-01-04", "2026-01-05", "2026-01-06"]);
        assert!(folder.0.join("notes.txt").exists());
    }

    #[test]
    fn a_wrong_clock_does_not_delete_the_history() {
        let folder = Folder::new("clock");
        let journal = Journal::new(folder.0.clone(), 30, 10_000);
        for day in 1..=25 {
            assert!(journal.add(&format!("2026-01-{day:02}"), &[at(day)]).unwrap());
        }
        for _ in 0..3 {
            assert!(journal.add("2026-07-25", &[at(1)]).unwrap());
        }
        assert_eq!(journal.days().unwrap().len(), 23 + 1);
        assert_eq!(journal.read("2026-01-25"), [at(25)]);
    }

    #[test]
    fn days_go_by_their_date() {
        let folder = Folder::new("dates");
        let journal = Journal::new(folder.0.clone(), 30, 10_000);
        // Not a file, so it cannot be deleted like one; the oldest of all.
        fs::create_dir_all(folder.0.join("2025-01-01.jsonl")).unwrap();
        for day in ["2025-11-30", "2026-01-29", "2026-01-30", "2026-02-10"] {
            fs::write(folder.0.join(format!("{day}.jsonl")), "").unwrap();
        }
        // The clock was wrong once.
        let future: Vec<String> = (1..=30).map(|day| format!("2027-06-{day:02}")).collect();
        for day in &future {
            fs::write(folder.0.join(format!("{day}.jsonl")), "").unwrap();
        }
        assert!(journal.add("2026-02-28", &[at(1)]).unwrap());
        let kept =
            [vec!["2025-01-01", "2026-01-30", "2026-02-10", "2026-02-28"], future.iter().map(|day| &**day).collect()];
        assert_eq!(journal.days().unwrap(), kept.concat());
        assert_eq!(journal.read("2026-02-28"), [at(1)]);
        for (day, next) in [
            ("2026-02-28", "2026-03-01"),
            ("2028-02-28", "2028-02-29"),
            ("2028-02-29", "2028-03-01"),
            ("2026-12-31", "2027-01-01"),
            ("2026-07-31", "2026-08-01"),
        ] {
            assert_eq!(number(next) - number(day), 1, "{day}");
        }
    }
}
