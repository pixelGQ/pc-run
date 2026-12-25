//! What is known about the jobs on a PC, and what follows from it. Three parts, none of which knows a system or a window:
//!
//! - `ticket`: a job that waits or runs, whatever program it came from;
//! - `rules`: who starts next, why each of the others waits and about how long, as pure functions of one state;
//! - `history`: what became of each job, kept on disk within limits, and the sum of a day.
//!
//! Today a watcher feeds it and compares the answers with what really happened. A program that starts jobs itself would ask
//! the same functions and do what they say.

pub mod history;
pub mod journal;
pub mod rules;
pub mod ticket;

/// Seconds since 1970, UTC, or a length of time.
pub type Seconds = i64;
