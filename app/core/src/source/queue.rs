//! STUB: the shared queue, a folder whose file names hold its state.
//!
//! The names are not fixed yet, so nothing is read here. For a real folder this source answers `NotReadable`;
//! it never shows made-up jobs as real ones. In the demo and in tests a made-up source stands behind it.
//!
//! For whoever writes the reader:
//! - only look: open with share read, write and delete (what the standard library asks Windows for), never lock a file,
//!   never open `pc.lock` in a way that could refuse somebody else;
//! - a file that somebody holds counts as alive;
//! - names are untrusted: `text::key` for projects, `text::clean` for the rest, at most `MAX_JOBS` jobs;
//! - `holds` gets the memory of every running job.

use super::made_up::MadeUp;
use super::{Answer, Facts, Source};
use crate::Seconds;

#[derive(Default)]
pub struct QueueFolder {
    stand_in: Option<MadeUp>,
}

impl QueueFolder {
    pub fn new() -> Self {
        Self::default()
    }

    pub fn made_up(stand_in: MadeUp) -> Self {
        Self { stand_in: Some(stand_in) }
    }
}

impl Source for QueueFolder {
    fn read(&mut self, now: Seconds) -> Facts {
        match &mut self.stand_in {
            Some(stand_in) => stand_in.read(now),
            None => Facts::only(Answer::NotReadable),
        }
    }
}
