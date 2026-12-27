//! The queue of tests on this PC: where the facts come from, the one picture made of them, and the pause file.
//! Nothing here opens a window, runs a program or trusts a text it reads.

pub mod board;
pub mod choices;
pub mod clock;
pub mod demo;
pub mod desk;
pub mod ends;
pub mod files;
pub mod pause;
pub mod place;
pub mod settings;
pub mod source;
pub mod text;
pub mod utc;
pub mod watch;
pub mod words;

/// Seconds since 1970, UTC. All times in this crate are of this kind.
pub type Seconds = i64;

pub fn now() -> Seconds {
    std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map_or(0, |time| time.as_secs() as Seconds)
}
