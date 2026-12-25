//! The day as people here count it: where midnight is, and what the date is called.

use crate::Seconds;
use time::OffsetDateTime;

const DAY: Seconds = 24 * 60 * 60;

/// How far the clock on the wall is ahead of UTC.
#[derive(Clone, Copy, Debug, Default, PartialEq)]
pub struct Zone(pub Seconds);

impl Zone {
    /// Asked anew each time: the clocks change twice a year while the program runs.
    #[cfg(windows)]
    pub fn here() -> Self {
        use windows_sys::Win32::System::Time::{GetTimeZoneInformation, TIME_ZONE_INFORMATION};
        const SUMMER: u32 = 2;
        let mut zone = TIME_ZONE_INFORMATION::default();
        // SAFETY: the structure is ours and of the size that the call fills.
        let season = unsafe { GetTimeZoneInformation(&mut zone) };
        if season == u32::MAX {
            return Self(0);
        }
        let more = if season == SUMMER { zone.DaylightBias } else { zone.StandardBias };
        Self(-60 * Seconds::from(zone.Bias + more))
    }

    #[cfg(not(windows))]
    pub fn here() -> Self {
        Self(0)
    }

    pub fn midnight(self, now: Seconds) -> Seconds {
        (now + self.0).div_euclid(DAY) * DAY - self.0
    }

    /// `2026-01-31`
    pub fn date(self, now: Seconds) -> String {
        let date = OffsetDateTime::from_unix_timestamp(now + self.0).unwrap_or(OffsetDateTime::UNIX_EPOCH).date();
        format!("{:04}-{:02}-{:02}", date.year(), u8::from(date.month()), date.day())
    }

    /// From eight in the morning until eleven at night somebody may sit here.
    pub fn is_day(self, now: Seconds) -> bool {
        (8 * 3600..23 * 3600).contains(&(now - self.midnight(now)))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_day_begins_at_midnight_here() {
        let now = 1_798_066_800; // 2026-12-23T23:00:00Z
        assert_eq!((Zone(0).date(now), Zone(0).midnight(now)), ("2026-12-23".into(), now - 23 * 3600));
        assert_eq!((Zone(7200).date(now), Zone(7200).midnight(now)), ("2026-12-24".into(), now - 3600));
        assert_eq!((Zone(-3600).date(now), Zone(-3600).midnight(now)), ("2026-12-23".into(), now - 22 * 3600));
        assert!(!Zone(0).is_day(now) && Zone(-3600).is_day(now) && !Zone(7200).is_day(now));
        assert!(Zone::here().0.abs() <= 14 * 3600);
    }
}
