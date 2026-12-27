//! The language of all words, also of those in the page.

use queue_core::settings::Language;
pub use queue_core::words::{ENGLISH, RUSSIAN, hint, menu};

pub fn language(chosen: Language) -> &'static str {
    match chosen {
        Language::Russian => RUSSIAN,
        Language::English => ENGLISH,
        Language::Auto => of_windows(),
    }
}

#[cfg(windows)]
fn of_windows() -> &'static str {
    const PRIMARY: u16 = 0x3ff;
    const LANG_RUSSIAN: u16 = 0x19;
    // SAFETY: takes nothing and gives a number.
    let id = unsafe { windows_sys::Win32::Globalization::GetUserDefaultUILanguage() };
    if id & PRIMARY == LANG_RUSSIAN { RUSSIAN } else { ENGLISH }
}

#[cfg(not(windows))]
fn of_windows() -> &'static str {
    ENGLISH
}
