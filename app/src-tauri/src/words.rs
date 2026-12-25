//! The few words outside the page, and the language of all of them.

use queue_core::board::{Icon, Picture};
use queue_core::settings::Language;

pub const RUSSIAN: &str = "ru";
pub const ENGLISH: &str = "en";

pub struct Menu {
    pub open: &'static str,
    pub quit: &'static str,
}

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

pub fn menu(language: &str) -> Menu {
    match language {
        RUSSIAN => Menu { open: "Открыть", quit: "Выйти" },
        _ => Menu { open: "Open", quit: "Quit" },
    }
}

/// What the icon says when the pointer rests on it, and what a screen reader reads.
pub fn hint(language: &str, picture: &Picture) -> String {
    let (running, waiting) = (picture.running.len(), picture.waiting.len());
    let state = match (language, picture.icon) {
        (RUSSIAN, Icon::Paused) => format!("тесты на паузе, ждут {waiting}"),
        (RUSSIAN, Icon::Running) => format!("тестов идёт {running}, ждут {waiting}"),
        (RUSSIAN, Icon::Idle) => format!("тесты не идут, ждут {waiting}"),
        (_, Icon::Paused) => format!("tests paused, {waiting} waiting"),
        (_, Icon::Running) => format!("{running} running, {waiting} waiting"),
        (_, Icon::Idle) => format!("nothing runs, {waiting} waiting"),
    };
    let long = picture.waiting.iter().filter(|job| job.late).count();
    match language {
        _ if long == 0 || picture.icon == Icon::Paused => format!("Test Queue: {state}"),
        RUSSIAN => format!("Test Queue: {state}, долго ждут: {long}"),
        _ => format!("Test Queue: {state}, long wait: {long}"),
    }
}
