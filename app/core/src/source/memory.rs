//! The memory of this PC, from the system.

use super::{Answer, Facts, Memory, Source};
use crate::Seconds;

pub struct SystemMemory;

impl Source for SystemMemory {
    fn read(&mut self, _now: Seconds) -> Facts {
        match measure().filter(|memory| memory.total_mb > 0 && memory.free_mb <= memory.total_mb) {
            Some(memory) => Facts { memory: Some(memory), ..Facts::only(Answer::On) },
            None => Facts::only(Answer::Failed),
        }
    }
}

#[cfg(windows)]
fn measure() -> Option<Memory> {
    use windows_sys::Win32::System::SystemInformation::{GlobalMemoryStatusEx, MEMORYSTATUSEX};
    let mut status = MEMORYSTATUSEX { dwLength: size_of::<MEMORYSTATUSEX>() as u32, ..Default::default() };
    // SAFETY: the structure is ours and says its own size, as the call asks for.
    let answered = unsafe { GlobalMemoryStatusEx(&mut status) } != 0;
    answered.then_some(Memory { total_mb: status.ullTotalPhys >> 20, free_mb: status.ullAvailPhys >> 20 })
}

/// For tests and for work on the program outside Windows.
#[cfg(not(windows))]
fn measure() -> Option<Memory> {
    let text = std::fs::read_to_string("/proc/meminfo").ok()?;
    let line = |name: &str| -> Option<u64> {
        let rest = text.lines().find_map(|line| line.strip_prefix(name))?;
        rest.split_whitespace().next()?.parse::<u64>().ok().map(|kb| kb / 1024)
    };
    Some(Memory { total_mb: line("MemTotal:")?, free_mb: line("MemAvailable:")? })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn this_machine_answers() {
        assert_eq!(SystemMemory.read(0).answer, Answer::On);
    }
}
