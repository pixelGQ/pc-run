//! Two halves of the running program: the watcher reads everything again and again on a thread of its own,
//! the desk holds the latest picture and the switch.

use crate::Seconds;
use crate::board::{Board, Ends, Kept, Picture, Reading};
use crate::clock::Zone;
use crate::demo;
use crate::language::LanguageStore;
use crate::pause::{LONGEST, Pause, PauseStore};
use crate::settings::{Language, Settings};
use crate::source::made_up::Scene;
use crate::source::memory::SystemMemory;
use crate::source::processors::{self, Processors};
use crate::source::{Answer, Facts, Source, connect};
use crate::watch::{Around, Watch};
use queue_engine::history::Day;
use queue_engine::journal::Journal;
use std::fs::{self, OpenOptions};
use std::io::{self, Write};
use std::ops::RangeInclusive;
use std::path::{Path, PathBuf};
use std::thread;

/// So long a pause can still take. All have an end, so that a forgotten one does not hold the tests for days.
const LENGTHS: RangeInclusive<Seconds> = 60..=LONGEST;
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
    MadeUp { day: Option<Day>, busy: Option<u8> },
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
            history: History::MadeUp { day: demo::today(scene, now), busy: demo::busy(scene) },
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
        let (today, history, busy) = match &mut self.history {
            History::MadeUp { day, busy } => (day.clone(), None, *busy),
            History::Kept { watch, processors } => {
                let pause = self.settings.pause_file.clone().and_then(|file| PauseStore::File(file).read(now));
                let busy = processors.busy();
                let around = Around { memory: memory.memory, busy, paused: pause.is_some() };
                let day = watch.see(now, Zone::here(), &mut sources, around);
                let kept = Kept { folder: watch.folder(), works: watch.works() };
                (Some(day), Some(kept), busy.map(|busy| (100.0 * busy / processors::all()).round().min(100.0) as u8))
            }
        };
        let picture = self.board.merge(&self.settings, now, Reading { sources, memory, today });
        Look { picture: Picture { history, busy, ..picture }, settings: self.settings.clone() }
    }
}

pub struct Desk {
    pub settings: Settings,
    pub picture: Picture,
    pause: PauseStore,
    /// What this program knows about a pause of its own beyond the file, by the time that stands there.
    ends: Option<(Seconds, Ends)>,
    /// What failed while no page was there to say so: `pause` or `resume`.
    pub trouble: Option<&'static str>,
    language: LanguageStore,
}

impl Desk {
    /// The language is known from the first moment on, before anybody has looked.
    pub fn new(language: LanguageStore) -> Self {
        let settings = Settings { language: language.read().unwrap_or_default(), ..Settings::default() };
        let (picture, pause) = (Picture::default(), PauseStore::Memory(None));
        Self { settings, picture, pause, ends: None, trouble: None, language }
    }

    pub fn demo(scene: Scene, now: Seconds, language: Language) -> Self {
        let settings = Settings { language, ..demo::settings(scene) };
        let (pause, ends) = demo::pause(scene, now);
        Self { settings, pause, ends, ..Self::new(LanguageStore::Memory(language)) }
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
        self.show_pause(now);
    }

    fn show_pause(&mut self, now: Seconds) {
        let pause = self.pause.read(now);
        let until = pause.as_ref().and_then(|pause| pause.until);
        let known = self.ends.filter(|(time, _)| Some(*time) == until);
        self.picture.set_pause(pause);
        self.picture.pause_ends = known.map_or(Ends::Time, |(_, ends)| ends);
    }

    /// Begins a pause, or gives the one that is on another end. None: until the person goes on.
    pub fn pause(&mut self, until: Option<Seconds>, now: Seconds) -> io::Result<()> {
        let ends = if until.is_some() { Ends::Time } else { Ends::Person };
        self.pause_until(until.unwrap_or(now + LONGEST), ends, now)
    }

    fn pause_until(&mut self, until: Seconds, ends: Ends, now: Seconds) -> io::Result<()> {
        self.may_pause()?;
        if !LENGTHS.contains(&(until - now)) {
            return Err(io::ErrorKind::InvalidInput.into());
        }
        let pause = self.pause.read(now).unwrap_or(Pause::new(now, None, false));
        self.pause.write(&pause.ending(until))?;
        (self.ends, self.trouble) = (Some((until, ends)), None);
        self.show_pause(now);
        Ok(())
    }

    /// The tests that still run shall not be waited for. The pause stays as it is otherwise.
    pub fn stop(&mut self, now: Seconds) -> io::Result<()> {
        self.may_pause()?;
        let pause = self.pause.read(now).ok_or(io::ErrorKind::NotFound)?;
        self.pause.write(&Pause { stop: true, ..pause })?;
        self.show_pause(now);
        Ok(())
    }

    pub fn resume(&mut self, now: Seconds) -> io::Result<()> {
        self.may_pause()?;
        self.pause.remove()?;
        self.trouble = None;
        self.show_pause(now);
        Ok(())
    }

    fn may_pause(&self) -> io::Result<()> {
        if self.settings.can_pause() { Ok(()) } else { Err(io::ErrorKind::PermissionDenied.into()) }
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
