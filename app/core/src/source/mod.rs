//! Where the facts come from. Every source, whatever its kind, answers the same question in the same form.
//! A new kind needs a file here, a variant of `settings::Kind` and a line in `connect`.

pub mod greeting;
pub mod made_up;
pub mod memory;
pub mod queue;
pub mod status;

use crate::Seconds;
use crate::settings::{Connector, Kind};
use serde::Serialize;

/// Lengths of texts from outside, in characters.
pub const TITLE: usize = 80;
pub const DETAIL: usize = 80;
/// More jobs than this in one list are not shown.
pub const MAX_JOBS: usize = 100;
/// A job that has ended is forgotten after this time.
pub const REMEMBERED: Seconds = 24 * 60 * 60;

pub trait Source: Send {
    /// May take some seconds, never longer. Whatever goes wrong is said in `answer`.
    fn read(&mut self, now: Seconds) -> Facts;
}

pub fn connect(connector: &Connector) -> Box<dyn Source> {
    match &connector.kind {
        Kind::Status { folder } => Box::new(status::StatusFolder::new(folder.clone())),
        Kind::Queue { .. } => Box::new(queue::QueueFolder::new()),
        Kind::Greeting { port, project, memory_mb } => {
            Box::new(greeting::Greeting::new(*port, project.clone(), *memory_mb))
        }
    }
}

#[derive(Clone, Copy, Debug, Default, PartialEq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum Answer {
    On,
    /// It is switched off, which is nothing wrong.
    Off,
    /// It does not answer as agreed. What it said before is unknown now, not over.
    #[default]
    Failed,
    /// The program cannot read this kind yet.
    NotReadable,
}

#[derive(Clone, Debug, Default, PartialEq)]
pub struct Facts {
    pub answer: Answer,
    pub running: Vec<Job>,
    /// In the order in which they will start.
    pub waiting: Vec<Job>,
    /// Ends with a result, from a source that knows them.
    pub ended: Vec<Ended>,
    /// Memory of the running jobs.
    pub holds: Vec<Share>,
    /// Memory of the whole machine behind this source. Another source may count the same memory.
    pub machine: Option<Share>,
    /// So many files or lines were not understood.
    pub unread: usize,
    pub memory: Option<Memory>,
}

impl Facts {
    pub fn only(answer: Answer) -> Self {
        Self { answer, ..Self::default() }
    }
}

#[derive(Clone, Debug, Default, PartialEq, Serialize)]
pub struct Job {
    /// The same in every reading, and different between the jobs of one source.
    pub id: String,
    pub project: String,
    pub title: String,
    pub detail: String,
    /// Start of a running job, arrival of a waiting one.
    pub since: Option<Seconds>,
    /// How long it usually runs, in seconds.
    pub expected: Option<u32>,
    /// How long it may run, in seconds.
    pub limit: Option<u32>,
}

#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct Ended {
    pub id: String,
    pub project: String,
    pub title: String,
    pub detail: String,
    pub at: Seconds,
    pub result: Outcome,
}

#[derive(Clone, Copy, Debug, PartialEq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum Outcome {
    Passed,
    Failed,
    Stopped,
    /// Nobody has reported about it for too long.
    Lost,
    /// It is gone, and nobody said how it ended.
    Unknown,
}

/// Memory that is taken for tests, whether they use it or not.
#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct Share {
    pub project: String,
    pub mb: u64,
}

#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Memory {
    pub total_mb: u64,
    pub free_mb: u64,
}
