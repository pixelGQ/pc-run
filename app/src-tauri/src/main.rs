//! Test Queue: an icon in the tray, a flyout above it, and one switch. Everything it knows comes from `queue_core`.
//!
//!     test-queue.exe                  starts and opens the flyout; if it runs already, only opens it
//!     test-queue.exe --quiet          starts without the flyout (autostart)
//!     test-queue.exe --demo [scene]   made-up jobs; the scenes are in the menu of the icon
//!     test-queue.exe --clean-up       ends a pause; the uninstaller calls it
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod autostart;
mod commands;
mod flyout;
mod program;
mod steam;
mod tray;
mod words;

use program::Program;
use queue_core::source::made_up::Scene;
use std::path::PathBuf;
use std::process::ExitCode;
use tauri::{Manager, RunEvent, WindowEvent};

fn main() -> ExitCode {
    let context = tauri::generate_context!();
    let Some(folder) = std::env::var_os("APPDATA").map(PathBuf::from) else { return ExitCode::FAILURE };
    let own = &context.config().identifier;
    let settings_file = folder.join(own).join("settings.json");
    // Beside the browser's files: the uninstaller removes both, and it does not travel with a roaming profile.
    let Some(local) = std::env::var_os("LOCALAPPDATA").map(PathBuf::from) else { return ExitCode::FAILURE };
    let history_folder = local.join(own).join("history");

    let arguments: Vec<String> = std::env::args().skip(1).collect();
    let has = |name: &str| arguments.iter().any(|argument| argument == name);
    if has("--clean-up") {
        let done = queue_core::desk::clean_up(&settings_file).is_ok();
        return if done { ExitCode::SUCCESS } else { ExitCode::FAILURE };
    }
    let quiet = has("--quiet");
    let scene = has("--demo").then(|| arguments.iter().find_map(|name| Scene::named(name)).unwrap_or(Scene::Running));

    let app = tauri::Builder::default()
        // The first plugin, as its documentation asks: a second start ends here and opens the flyout of the first.
        .plugin(tauri_plugin_single_instance::init(|app, _, _| flyout::open(app)))
        .invoke_handler(tauri::generate_handler![
            commands::view,
            commands::fit,
            commands::close,
            commands::pause,
            commands::stop,
            commands::resume,
            commands::autostart,
            commands::language,
            commands::pause_while_playing,
            commands::set_up,
        ])
        .setup(move |app| {
            let (program, words) = Program::new(settings_file, history_folder, scene);
            app.manage(program);
            tray::create(app.handle())?;
            program::watch(app.handle().clone(), words, scene, quiet);
            Ok(())
        })
        .build(context);
    let Ok(app) = app else { return ExitCode::FAILURE };
    app.run(|app, event| match event {
        // The last window has gone; the program lives in the tray. Quit in the menu comes with a code.
        RunEvent::ExitRequested { code: None, api, .. } => api.prevent_exit(),
        RunEvent::WindowEvent { event: WindowEvent::Focused(false), .. } => flyout::close_when_left(app),
        RunEvent::WindowEvent { event: WindowEvent::Destroyed, .. } => flyout::closed(app),
        _ => {}
    });
    ExitCode::SUCCESS
}
