//! Times as they stand in files: `2026-01-31T10:00:00Z`, always UTC.

use crate::Seconds;
use std::io;
use time::{OffsetDateTime, UtcOffset, format_description::well_known::Rfc3339};

pub fn parse(text: &str) -> Option<Seconds> {
    let time = OffsetDateTime::parse(text, &Rfc3339).ok()?;
    (time.offset() == UtcOffset::UTC).then(|| time.unix_timestamp())
}

pub fn format(time: Seconds) -> io::Result<String> {
    OffsetDateTime::from_unix_timestamp(time).map_err(io::Error::other)?.format(&Rfc3339).map_err(io::Error::other)
}
