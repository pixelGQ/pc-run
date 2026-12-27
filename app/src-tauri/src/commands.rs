//! Everything the page can ask for. Each answer is the whole view, so the page never puts two of them together.
//! `async` keeps them off the main thread: they touch files, and the window answers on the main thread.

use crate::program::{Ask, Program};
use crate::{autostart as entry, flyout, tray, words};
use queue_core::board::Picture;
use queue_core::desk::{self, Desk};
use queue_core::settings::Language;
use queue_core::source::made_up::Scene;
use queue_core::{Seconds, now};
use serde::Serialize;
use std::io::{self, ErrorKind};
use std::sync::atomic::Ordering;
use tauri::{AppHandle, State};

#[derive(Serialize)]
pub struct View {
    picture: Picture,
    /// The one that is shown, and the choice behind it: `auto`, `ru` or `en`.
    language: &'static str,
    language_choice: &'static str,
    version: &'static str,
    demo: bool,
    settings_file: String,
    settings_exist: bool,
    problems: Vec<String>,
    trouble: Option<&'static str>,
    autostart: bool,
    pause_while_playing: bool,
}

/// The page has words of its own for whatever fails.
#[derive(Serialize)]
pub struct Failed;

type Answer = Result<View, Failed>;

/// Fails until the first look is done, and the page asks again.
fn answer(program: &Program) -> Answer {
    let (picture, settings, trouble) = {
        let desk = program.desk();
        (desk.picture.clone(), desk.settings.clone(), desk.trouble())
    };
    if picture.now == 0 {
        return Err(Failed);
    }
    Ok(View {
        // The page counts on from here, and the look may be some seconds old.
        picture: Picture { now: now(), ..picture },
        language: words::language(settings.language),
        language_choice: settings.language.word(),
        version: env!("CARGO_PKG_VERSION"),
        demo: program.demo,
        settings_file: program.settings_file.display().to_string(),
        settings_exist: !program.demo && program.settings_file.exists(),
        problems: settings.problems,
        trouble,
        autostart: if program.demo { program.demo_autostart.load(Ordering::Relaxed) } else { entry::is_on() },
        pause_while_playing: settings.pause_while_playing,
    })
}

#[tauri::command(async)]
pub fn view(program: State<'_, Program>) -> Answer {
    answer(&program)
}

fn switch(app: &AppHandle, program: &Program, how: impl FnOnce(&mut Desk) -> io::Result<()>) -> Answer {
    how(&mut program.desk()).map_err(|_| Failed)?;
    tray::show(app);
    answer(program)
}

/// `until` in seconds since 1970, or none: until the person goes on. The same command changes the end of a pause.
#[tauri::command(async)]
pub fn pause(app: AppHandle, program: State<'_, Program>, until: Option<Seconds>) -> Answer {
    switch(&app, &program, |desk| desk.pause(until, now()))
}

#[tauri::command(async)]
pub fn stop(app: AppHandle, program: State<'_, Program>) -> Answer {
    switch(&app, &program, |desk| desk.stop(now()))
}

#[tauri::command(async)]
pub fn resume(app: AppHandle, program: State<'_, Program>) -> Answer {
    switch(&app, &program, |desk| desk.resume(now()))
}

#[tauri::command(async)]
pub fn autostart(program: State<'_, Program>, on: bool) -> Answer {
    if program.demo {
        program.demo_autostart.store(on, Ordering::Relaxed);
    } else {
        entry::set(on).map_err(|_| Failed)?;
    }
    answer(&program)
}

/// Why a choice does not stand in the settings file.
fn not_saved(error: io::Error) -> &'static str {
    if error.kind() == ErrorKind::ReadOnlyFilesystem { "read_only" } else { OTHER }
}
const OTHER: &str = "other";

#[tauri::command(async)]
pub fn language(app: AppHandle, program: State<'_, Program>, name: String) -> Result<View, &'static str> {
    let language = Language::named(&name).ok_or(OTHER)?;
    program.desk().set_language(language).map_err(not_saved)?;
    tray::show(&app);
    answer(&program).map_err(|_| OTHER)
}

/// The next look begins or ends the pause of a game that runs now.
#[tauri::command(async)]
pub fn pause_while_playing(program: State<'_, Program>, on: bool) -> Result<View, &'static str> {
    program.desk().set_pause_while_playing(on).map_err(not_saved)?;
    program.ask(Ask::Look);
    answer(&program).map_err(|_| OTHER)
}

/// Answers when the next look has found the new folder, or after three seconds.
#[tauri::command(async)]
pub fn set_up(program: State<'_, Program>) -> Answer {
    if program.demo {
        program.ask(Ask::Show(Scene::Fresh));
    } else {
        let language = program.desk().settings.language;
        desk::set_up(&program.settings_file, language).map_err(|_| Failed)?;
        program.ask(Ask::Look);
    }
    for _ in 0..30 {
        if !program.desk().picture.sources.is_empty() {
            break;
        }
        std::thread::sleep(std::time::Duration::from_millis(100));
    }
    answer(&program)
}

#[tauri::command(async)]
pub fn fit(app: AppHandle, height: f64) -> Result<(), Failed> {
    flyout::fit(&app, height).map_err(|_| Failed)
}

#[tauri::command(async)]
pub fn close(app: AppHandle) {
    flyout::close(&app);
}
