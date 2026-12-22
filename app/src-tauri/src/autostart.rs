//! Start with Windows, for this user only: one value in the user's own Run key, which the installer also writes
//! and the uninstaller removes. The Task Manager can switch such an entry off without removing it.

#[cfg(windows)]
mod entry {
    use std::io;
    use windows_registry::CURRENT_USER;

    /// The product name, as in the installer.
    const NAME: &str = "Test Queue";
    const RUN: &str = r"Software\Microsoft\Windows\CurrentVersion\Run";
    const APPROVED: &str = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run";

    pub fn is_on() -> bool {
        let there = CURRENT_USER.open(RUN).and_then(|key| key.get_string(NAME)).is_ok();
        // The Task Manager's note: an odd first byte is "off".
        let note = CURRENT_USER.open(APPROVED).and_then(|key| key.get_value(NAME));
        there && note.ok().and_then(|note| note.first().copied()).is_none_or(|first| first % 2 == 0)
    }

    pub fn set(on: bool) -> io::Result<()> {
        // The note goes either way, so that "on" is on.
        if let Ok(key) = CURRENT_USER.options().write().open(APPROVED) {
            let _ = key.remove_value(NAME);
        }
        let key = CURRENT_USER.create(RUN)?;
        if on {
            let program = std::env::current_exe()?;
            key.set_string(NAME, format!("\"{}\" --quiet", program.display()))?;
        } else if key.get_string(NAME).is_ok() {
            key.remove_value(NAME)?;
        }
        Ok(())
    }
}

#[cfg(not(windows))]
mod entry {
    pub fn is_on() -> bool {
        false
    }

    pub fn set(_on: bool) -> std::io::Result<()> {
        Err(std::io::ErrorKind::Unsupported.into())
    }
}

pub use entry::{is_on, set};
