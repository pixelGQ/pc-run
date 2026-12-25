//! Two halves of the running program: the watcher reads everything again and again on a thread of its own,
//! the desk holds the latest picture and the switch.

use crate::Seconds;
use crate::board::{Board, Kept, Picture, Reading};
use crate::clock::Zone;
use crate::demo;
use crate::language::LanguageStore;
use crate::pause::{Pause, PauseStore};
use crate::settings::{Language, Settings};
use crate::source::made_up::Scene;
use crate::source::memory::SystemMemory;
use crate::source::processors::Processors;
use crate::source::{Answer, Facts, Source, connect};
use crate::watch::{Around, Watch};
use queue_engine::history::Day;
use queue_engine::journal::Journal;
use std::fs::{self, OpenOptions};
use std::io::{self, Write};
use std::path::{Path, PathBuf};
use std::thread;

/// The lengths of a pause that the page offers. All have an end, so that a forgotten one does not hold the tests for days.
const MINUTES: [u32; 4] = [30, 60, 120, 720];
/// The history keeps so many days, and at most so many bytes for each; a busy day needs a tenth of that.
const DAYS: usize = 30;
const DAY_BYTES: u64 = 4 * 1024 * 1024;

pub struct Watcher {
    /// None in the demo.
    file: Option<PathBuf>,
    settings: Settings,
    sources: Vec<Box<dyn Source>>,
    memory: Box<dyn Source>,
    board: Board,
    history: History,
}

/// Where the sum of the day comes from.
enum History {
    Kept { watch: Box<Watch>, processors: Processors },
    MadeUp(Option<Day>),
}

/// One look at everything.
pub struct Look {
    pub settings: Settings,
    pub picture: Picture,
}

impl Watcher {
    /// The history goes into a folder of its own, which is made when there is something to write.
    pub fn new(settings_file: PathBuf, history_folder: PathBuf) -> Self {
        let settings = Settings::default();
        let watch = Watch::new(Journal::new(history_folder, DAYS, DAY_BYTES), crate::now(), Zone::here());
        Self {
            file: Some(settings_file),
            settings,
            sources: Vec::new(),
            memory: Box::new(SystemMemory),
            board: Board::default(),
            history: History::Kept { watch: Box::new(watch), processors: Processors::new() },
        }
    }

    pub fn demo(scene: Scene, now: Seconds) -> Self {
        Self {
            file: None,
            settings: demo::settings(scene),
            sources: demo::sources(scene, now),
            memory: demo::memory(scene, now),
            board: Board::default(),
            history: History::MadeUp(demo::today(scene, now)),
        }
    }

    /// The settings file counts anew each time, so a change in it needs no new start.
    pub fn look(&mut self, now: Seconds) -> Look {
        if let Some(file) = &self.file {
            let settings = Settings::load(file);
            if settings.sources != self.settings.sources {
                self.sources = settings.sources.iter().map(connect).collect();
            }
            self.settings = settings;
        }
        // Side by side: one that takes its three seconds does not hold up the others.
        let facts: Vec<Facts> = thread::scope(|scope| {
            let threads: Vec<_> = self.sources.iter_mut().map(|source| scope.spawn(|| source.read(now))).collect();
            threads.into_iter().map(|one| one.join().unwrap_or(Facts::only(Answer::Failed))).collect()
        });
        let mut sources: Vec<_> = self.settings.sources.iter().cloned().zip(facts).collect();
        let memory = self.memory.read(now);
        let (today, history) = match &mut self.history {
            History::MadeUp(day) => (day.clone(), None),
            History::Kept { watch, processors } => {
                let pause = self.settings.pause_file.clone().and_then(|file| PauseStore::File(file).read(now));
                let around = Around { memory: memory.memory, busy: processors.busy(), paused: pause.is_some() };
                let day = watch.see(now, Zone::here(), &mut sources, around);
                (Some(day), Some(Kept { folder: watch.folder(), works: watch.works() }))
            }
        };
        let picture = self.board.merge(&self.settings, now, Reading { sources, memory, today });
        Look { picture: Picture { history, ..picture }, settings: self.settings.clone() }
    }
}

pub struct Desk {
    pub settings: Settings,
    pub picture: Picture,
    pause: PauseStore,
    language: LanguageStore,
}

impl Desk {
    /// The language is known from the first moment on, before anybody has looked.
    pub fn new(language: LanguageStore) -> Self {
        let settings = Settings { language: language.read().unwrap_or_default(), ..Settings::default() };
        Self { settings, picture: Picture::default(), pause: PauseStore::Memory(None), language }
    }

    pub fn demo(scene: Scene, now: Seconds, language: Language) -> Self {
        let settings = Settings { language, ..demo::settings(scene) };
        Self { settings, pause: demo::pause(scene, now), ..Self::new(LanguageStore::Memory(language)) }
    }

    /// The pause and the language are read here, at the last moment, so that a slow look cannot bring back one that was just
    /// changed.
    pub fn take(&mut self, look: Look, now: Seconds) {
        if look.settings.pause_file != self.settings.pause_file {
            self.pause = look.settings.pause_file.clone().map_or(PauseStore::Memory(None), PauseStore::File);
        }
        let language = self.language.read().unwrap_or(self.settings.language);
        self.settings = Settings { language, ..look.settings };
        self.picture = look.picture;
        self.picture.set_pause(self.pause.read(now));
    }

    pub fn pause(&mut self, minutes: u32, now: Seconds) -> io::Result<()> {
        if !self.settings.can_pause() || !MINUTES.contains(&minutes) {
            return Err(io::ErrorKind::PermissionDenied.into());
        }
        self.pause.write(&Pause::new(now, Some(minutes), false))?;
        self.picture.set_pause(self.pause.read(now));
        Ok(())
    }

    pub fn resume(&mut self, now: Seconds) -> io::Result<()> {
        if !self.settings.can_pause() {
            return Err(io::ErrorKind::PermissionDenied.into());
        }
        self.pause.remove()?;
        self.picture.set_pause(self.pause.read(now));
        Ok(())
    }

    pub fn choose(&mut self, language: Language) -> io::Result<()> {
        self.language.write(language)?;
        self.settings.language = language;
        Ok(())
    }
}

/// The first start: a settings file with one status folder beside it. A file that is there stays as it is.
pub fn set_up(settings_file: &Path, language: Language) -> io::Result<()> {
    let folder = settings_file.with_file_name("status");
    fs::create_dir_all(&folder)?;
    let mut file = OpenOptions::new().write(true).create_new(true).open(settings_file)?;
    file.write_all(Settings::starter(&folder, language).as_bytes())
}

/// Before the program is removed: without it nobody could end a pause any more.
pub fn clean_up(settings_file: &Path) -> io::Result<()> {
    match Settings::load(settings_file) {
        settings if settings.can_pause() => settings.pause_file.map_or(Ok(()), |file| PauseStore::File(file).remove()),
        _ => Ok(()),
    }
}
