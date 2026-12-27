//! What the parts of the program share, and the thread that looks at the sources.

use crate::{flyout, steam, tray};
use queue_core::desk::{Desk, Watcher};
use queue_core::now;
use queue_core::settings::Language;
use queue_core::source::made_up::Scene;
use std::path::PathBuf;
use std::sync::atomic::AtomicBool;
use std::sync::mpsc::{Receiver, RecvTimeoutError, Sender, channel};
use std::sync::{Mutex, MutexGuard, PoisonError};
use std::thread;
use std::time::Duration;
use tauri::{AppHandle, Manager};

const OPEN: Duration = Duration::from_secs(2);
const CLOSED: Duration = Duration::from_secs(10);

pub struct Program {
    pub settings_file: PathBuf,
    pub history_folder: PathBuf,
    pub demo: bool,
    /// The switch in the demo, where the real autostart stays as it is.
    pub demo_autostart: AtomicBool,
    pub flyout: Mutex<flyout::State>,
    pub tray: Mutex<tray::Shown>,
    desk: Mutex<Desk>,
    ask: Mutex<Sender<Ask>>,
}

/// What the watching thread can be asked for.
pub enum Ask {
    Look,
    Show(Scene),
}

impl Program {
    pub fn new(settings_file: PathBuf, history_folder: PathBuf, scene: Option<Scene>) -> (Self, Receiver<Ask>) {
        let (ask, asked) = channel();
        let real = || Desk::new(&settings_file);
        let desk = scene.map_or_else(real, |scene| Desk::demo(scene, now(), Language::Auto));
        let program = Self {
            settings_file,
            history_folder,
            demo: scene.is_some(),
            demo_autostart: AtomicBool::new(true),
            flyout: Mutex::default(),
            tray: Mutex::default(),
            desk: Mutex::new(desk),
            ask: Mutex::new(ask),
        };
        (program, asked)
    }

    /// Held only for moments, and never while a window or the tray is asked for something: they answer on the main
    /// thread, which may be waiting here.
    pub fn desk(&self) -> MutexGuard<'_, Desk> {
        lock(&self.desk)
    }

    pub fn ask(&self, ask: Ask) {
        // Without the thread there is nothing to ask; the program is ending.
        let _ = lock(&self.ask).send(ask);
    }
}

/// A thread that failed while it held the lock leaves nothing half done here.
pub fn lock<T>(mutex: &Mutex<T>) -> MutexGuard<'_, T> {
    mutex.lock().unwrap_or_else(PoisonError::into_inner)
}

/// Looks every ten seconds, every two while the flyout is open, and at once when asked.
pub fn watch(app: AppHandle, asked: Receiver<Ask>, scene: Option<Scene>, quiet: bool) {
    thread::spawn(move || {
        let program = app.state::<Program>();
        let mut watcher = match scene {
            Some(scene) => Watcher::demo(scene, now()),
            None => Watcher::new(program.settings_file.clone(), program.history_folder.clone()),
        };
        let mut first = true;
        loop {
            let look = watcher.look(now());
            let game = if program.demo { None } else { steam::plays() };
            {
                let mut desk = program.desk();
                desk.take(look, now());
                if !program.demo {
                    desk.play(game, now());
                }
            }
            tray::show(&app);
            if first && !quiet {
                flyout::open(&app);
            }
            first = false;
            flyout::close_when_forgotten(&app);
            let pause = if flyout::is_open(&app) { OPEN } else { CLOSED };
            match asked.recv_timeout(pause) {
                Ok(Ask::Show(scene)) => {
                    watcher = Watcher::demo(scene, now());
                    let mut desk = program.desk();
                    *desk = Desk::demo(scene, now(), desk.settings.language);
                }
                Ok(Ask::Look) | Err(RecvTimeoutError::Timeout) => {}
                Err(RecvTimeoutError::Disconnected) => return,
            }
        }
    });
}
