//! The few words outside the page: the icon's menu, and what it says when the pointer rests on it. All others are in `ui/texts.js`.

use crate::board::{Icon, Picture};

pub const RUSSIAN: &str = "ru";
pub const ENGLISH: &str = "en";

pub struct Menu {
    pub open: &'static str,
    pub one_hour: &'static str,
    pub two_hours: &'static str,
    pub until_resumed: &'static str,
    pub resume: &'static str,
    pub quit: &'static str,
}

pub fn menu(language: &str) -> Menu {
    match language {
        RUSSIAN => Menu {
            open: "Открыть",
            one_hour: "Пауза на 1 час",
            two_hours: "Пауза на 2 часа",
            until_resumed: "Пауза, пока не продолжу",
            resume: "Продолжить тесты",
            quit: "Выйти",
        },
        _ => Menu {
            open: "Open",
            one_hour: "Pause for 1 hour",
            two_hours: "Pause for 2 hours",
            until_resumed: "Pause until I resume",
            resume: "Resume the tests",
            quit: "Quit",
        },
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
