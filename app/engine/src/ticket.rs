//! A job as the rules see it. All times are lengths, "so many seconds ago", so that no function needs a clock.

use crate::Seconds;
use serde::{Deserialize, Serialize};

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq, PartialOrd, Ord, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Kind {
    /// One command among others in a shared machine.
    #[default]
    Small,
    /// Everything a project has, in a machine of its own.
    Check,
    /// A build or a trial in a machine of its own.
    Build,
    /// The whole PC for some minutes.
    Booking,
}

impl Kind {
    pub fn is_small(&self) -> bool {
        *self == Self::Small
    }
}

/// Who may go before the others.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq, Serialize, Deserialize)]
pub enum Way {
    #[default]
    #[serde(rename = "")]
    Ordinary,
    /// A merge or a release waits for it.
    #[serde(rename = "first")]
    First,
    /// Somebody has a fault right now.
    #[serde(rename = "urgent")]
    Urgent,
}

impl Way {
    pub fn is_ordinary(&self) -> bool {
        *self == Self::Ordinary
    }
}

/// What a job waits for.
#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Why {
    /// Others are before it.
    Turn,
    /// All places are taken.
    Place,
    /// Its chat has as many places as it gets while others wait.
    Tree,
    Processors,
    Memory,
    Disk,
    /// Room is being kept for one that has waited too long.
    Kept,
    /// Another job has a machine of its own, and only one may.
    Check,
    /// Somebody has the whole PC, or gets it next.
    Booking,
    /// A booking whose hour has had one already.
    Later,
    /// The owner uses the PC.
    Paused,
    /// The machine of the small jobs starts anew first.
    Restart,
}

#[derive(Clone, Debug, PartialEq, Deserialize)]
#[serde(default, deny_unknown_fields)]
pub struct Ticket {
    pub id: String,
    pub kind: Kind,
    pub project: String,
    /// Who asks: one chat of an agent, in whatever worktrees it works; where nobody says that, the worktree.
    pub tree: String,
    pub way: Way,
    /// Since it was sent, with the time in a pause.
    pub waits_s: Seconds,
    /// Of that, so much lay in a pause.
    pub pause_s: Seconds,
    /// What it is expected to take; of a running one, what it takes.
    pub mb: u64,
    pub processors: f64,
    /// How long the same command took last time; None: never seen.
    pub usual_s: Option<Seconds>,
    /// Since it started, for one that runs.
    pub for_s: Seconds,
    /// A new command that got a place for quick ones, to see whether it is one.
    pub on_trial: bool,
    /// Since when it is the next one and finds no room.
    pub no_room_s: Seconds,
    /// So many urgent ones went past it since room is kept for it.
    pub passed: u32,
}

impl Default for Ticket {
    fn default() -> Self {
        Self {
            id: String::new(),
            kind: Kind::Small,
            project: String::new(),
            tree: String::new(),
            way: Way::Ordinary,
            waits_s: 0,
            pause_s: 0,
            mb: 700,
            processors: 1.0,
            usual_s: None,
            for_s: 0,
            on_trial: false,
            no_room_s: 0,
            passed: 0,
        }
    }
}
