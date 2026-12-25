//! What became of the jobs, and the sum of a day. One record for each job, made when it is over.
//! No command stands in a record, only the kind of work it was: a command can hold a password.

use crate::Seconds;
use crate::ticket::{Kind, Way, Why};
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum End {
    Passed,
    Failed,
    /// Somebody stopped it.
    Stopped,
    /// It ended without saying anything about the code; `Lost` has the cause.
    NoResult,
    /// It is over, and nobody said how.
    #[default]
    Unknown,
}

/// Why there is no result.
#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Lost {
    /// It left the line before its turn.
    Left,
    /// The machine went off with its jobs.
    Machine,
    /// Its own program ended while its machine was still on.
    Died,
    /// It was over its longest time.
    Time,
    Memory,
    Disk,
    /// Nobody was there any more to take the result.
    Client,
    /// The packages did not fit.
    Packages,
    /// The PC needed its room too often.
    TakenBack,
    /// Nobody has reported about it for too long.
    Silent,
    /// None of these.
    Other,
}

/// What the rules said about the start of a job, from what was known just before it.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Judged {
    /// They would have started it too.
    Same,
    /// They would have started this one instead: project and worktree.
    Instead(String, String),
}

#[derive(Clone, Debug, Default, PartialEq, Serialize, Deserialize)]
#[serde(default)]
pub struct Record {
    pub project: String,
    /// The worktree or the note of the job.
    #[serde(skip_serializing_if = "String::is_empty")]
    pub tree: String,
    /// Such as `tests` or `script release.py`.
    #[serde(skip_serializing_if = "String::is_empty")]
    pub work: String,
    #[serde(skip_serializing_if = "Kind::is_small")]
    pub kind: Kind,
    #[serde(skip_serializing_if = "Way::is_ordinary")]
    pub way: Way,
    /// None: it ran already when it was seen first.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub came: Option<Seconds>,
    /// None: it never started.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub started: Option<Seconds>,
    pub ended: Seconds,
    /// So often it had to begin again; `started` is the last time.
    #[serde(skip_serializing_if = "is_zero")]
    pub again: u32,
    pub end: End,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub lost: Option<Lost>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub mb: Option<u64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub processors: Option<f64>,
    /// The seconds it waited for each reason.
    #[serde(skip_serializing_if = "BTreeMap::is_empty")]
    pub waited_for: BTreeMap<Why, Seconds>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub rules: Option<Judged>,
    /// When the rules would have started it first, if that was before its real start and all they need was known.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub rules_start: Option<Seconds>,
}

fn is_zero(number: &u32) -> bool {
    *number == 0
}

impl Record {
    pub fn waited(&self) -> Option<Seconds> {
        self.came.map(|came| (self.started.unwrap_or(self.ended) - came).max(0))
    }

    pub fn ran(&self) -> Seconds {
        self.started.map_or(0, |started| (self.ended - started).max(0))
    }

    /// Seconds of one processor since `from`. One is the least, also when nobody knows the number.
    pub fn used_since(&self, from: Seconds) -> f64 {
        let ran = self.started.map_or(0, |started| (self.ended - started.max(from)).max(0));
        self.processors.unwrap_or(1.0).max(1.0) * ran as f64
    }
}

/// The state of the PC at one moment, once a minute.
#[derive(Clone, Debug, Default, PartialEq, Serialize, Deserialize)]
#[serde(default)]
pub struct Moment {
    pub at: Seconds,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub free_mb: Option<u64>,
    /// Processors in use, by Windows and all its guests.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub busy: Option<f64>,
    pub small: usize,
    pub large: usize,
    pub waiting: usize,
}

/// One line of the journal.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Line {
    Job(Record),
    Pc(Moment),
}

/// A day so far, for people.
#[derive(Clone, Debug, Default, PartialEq, Serialize)]
pub struct Day {
    /// Since when somebody has watched, if not from the beginning of the day.
    pub since: Option<Seconds>,
    /// The one that used most stands first.
    pub projects: Vec<ProjectDay>,
    /// The most frequent cause first.
    pub lost: Vec<(Lost, usize)>,
    /// Over, and nobody said how.
    pub unknown: usize,
    /// Of so many starts the rules judged, and so many they would have made too.
    pub judged: usize,
    pub same: usize,
}

#[derive(Clone, Debug, Default, PartialEq, Serialize)]
pub struct ProjectDay {
    pub project: String,
    /// Of the processors' time that was reserved for all jobs, in percent. Nobody measures what they really use, and one whose
    /// number is not known counts as one processor.
    pub percent: u32,
    pub runs: usize,
    /// The wait in the middle of all, and the longest one, in seconds.
    pub usual_wait: Option<Seconds>,
    pub longest_wait: Option<Seconds>,
}

/// `open` are jobs that are not over: as records that end now.
pub fn day<'a>(ended: impl Iterator<Item = &'a Record>, open: &[Record], from: Seconds) -> Day {
    #[derive(Default)]
    struct Sum {
        used: f64,
        runs: usize,
        waits: Vec<Seconds>,
        longest: Option<Seconds>,
    }
    let (mut day, mut sums, mut lost) = (Day::default(), BTreeMap::<&str, Sum>::new(), BTreeMap::new());
    let ended: Vec<&Record> = ended.filter(|record| record.ended >= from).collect();
    for record in ended.iter().copied().chain(open) {
        let sum = sums.entry(&record.project).or_default();
        sum.used += record.used_since(from);
        sum.longest = sum.longest.max(record.waited());
        if record.started.is_some() {
            sum.runs += 1;
            sum.waits.extend(record.waited());
        }
        match &record.rules {
            Some(Judged::Same) => (day.judged, day.same) = (day.judged + 1, day.same + 1),
            Some(Judged::Instead(..)) => day.judged += 1,
            None => {}
        }
    }
    for record in ended {
        match record.end {
            End::NoResult => *lost.entry(record.lost.unwrap_or(Lost::Other)).or_insert(0) += 1,
            End::Unknown => day.unknown += 1,
            End::Passed | End::Failed | End::Stopped => {}
        }
    }
    day.lost = lost.into_iter().collect();
    day.lost.sort_by_key(|(_, count)| std::cmp::Reverse(*count));
    let all: f64 = sums.values().map(|sum| sum.used).sum();
    let mut projects: Vec<(f64, ProjectDay)> = sums
        .into_iter()
        .map(|(project, mut sum)| {
            sum.waits.sort_unstable();
            let one = ProjectDay {
                project: project.into(),
                percent: if all > 0.0 { (100.0 * sum.used / all).round() as u32 } else { 0 },
                runs: sum.runs,
                usual_wait: sum.waits.get(sum.waits.len() / 2).copied(),
                longest_wait: sum.longest,
            };
            (sum.used, one)
        })
        .collect();
    projects.sort_by(|a, b| b.0.total_cmp(&a.0));
    day.projects = projects.into_iter().map(|(_, one)| one).collect();
    day
}

#[cfg(test)]
mod tests {
    use super::*;

    fn record(project: &str, came: Seconds, started: Seconds, ended: Seconds) -> Record {
        Record {
            project: project.into(),
            came: Some(came),
            started: Some(started),
            ended,
            end: End::Passed,
            ..Record::default()
        }
    }

    #[test]
    fn a_day_is_summed_up() {
        let records = [
            record("a", 0, 10, 90), // yesterday
            Record { processors: Some(3.0), ..record("a", 90, 95, 200) },
            Record { rules: Some(Judged::Same), ..record("b", 100, 400, 500) },
            Record { rules: Some(Judged::Instead("a".into(), "x".into())), ..record("b", 100, 110, 120) },
            Record { end: End::NoResult, lost: Some(Lost::Left), started: None, ..record("b", 100, 0, 850) },
            Record { end: End::NoResult, ..record("b", 100, 105, 106) },
            Record { end: End::Unknown, came: None, ..record("a", 0, 105, 106) },
        ];
        let open = [Record { started: None, end: End::Unknown, ..record("c", 100, 0, 1000) }];
        let day = day(records.iter(), &open, 100);
        assert_eq!(day.projects.iter().map(|one| &*one.project).collect::<Vec<_>>(), ["a", "b", "c"]);
        let [a, b, c] = &day.projects[..] else { panic!() };
        assert_eq!((a.percent, a.runs, a.usual_wait, a.longest_wait), (73, 2, Some(5), Some(5)));
        assert_eq!((b.percent, b.runs, b.usual_wait, b.longest_wait), (27, 3, Some(10), Some(750)));
        assert_eq!((c.percent, c.runs, c.usual_wait, c.longest_wait), (0, 0, None, Some(900)));
        assert_eq!(day.lost, [(Lost::Left, 1), (Lost::Other, 1)]);
        assert_eq!((day.unknown, day.judged, day.same), (1, 2, 1));
    }

    #[test]
    fn a_line_is_short_and_comes_back_as_it_was() {
        let short = Line::Job(record("a", 1, 2, 3));
        let text = serde_json::to_string(&short).unwrap();
        assert_eq!(text, r#"{"job":{"project":"a","came":1,"started":2,"ended":3,"end":"passed"}}"#);
        let full = Line::Job(Record {
            tree: "tree".into(),
            kind: Kind::Check,
            way: Way::First,
            waited_for: [(Why::Check, 60)].into(),
            rules: Some(Judged::Instead("b".into(), "x".into())),
            lost: Some(Lost::TakenBack),
            ..record("a", 1, 2, 3)
        });
        for line in [short, full, Line::Pc(Moment { at: 5, busy: Some(3.5), ..Moment::default() })] {
            assert_eq!(serde_json::from_str::<Line>(&serde_json::to_string(&line).unwrap()).unwrap(), line);
        }
    }
}
