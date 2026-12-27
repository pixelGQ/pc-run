//! Two halves of the running program: the watcher reads everything again and again on a thread of its own,
//! the desk holds the latest picture and the switch.

use crate::Seconds;
use crate::board::{Board, Kept, Picture, Reading};
use crate::choices::{Choices, Chosen};
use crate::clock::Zone;
use crate::demo;
use crate::ends::{Ends, Known};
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
    ends: Known,
    game: Game,
    /// What failed while no page was there to say so: `pause` or `resume`.
    pub trouble: Option<&'static str>,
    choices: Choices,
}

#[derive(Clone, Copy, PartialEq)]
enum Game {
    None,
    /// One runs without a pause of its own, because the person has set one or it is just beginning.
    Runs,
    Paused,
    /// Its pause was ended before it. There is no other until the next game.
    Refused,
}

impl Desk {
    /// The language is known from the first moment on, before anybody has looked. Files of the program's own lie beside the settings.
    pub fn new(settings_file: &Path) -> Self {
        let ends = Known::load(settings_file.with_file_name("pause-ends.json"));
        Self { ends, ..Self::with(Choices::beside(settings_file.into())) }
    }

    fn with(choices: Choices) -> Self {
        let language = choices.read().map(|chosen| chosen.language).unwrap_or_default();
        let settings = Settings { language, ..Settings::default() };
        let (picture, pause) = (Picture::default(), PauseStore::Memory(None));
        Self { settings, picture, pause, ends: Known::default(), game: Game::None, trouble: None, choices }
    }

    pub fn demo(scene: Scene, now: Seconds, language: Language) -> Self {
        let settings = Settings { language, ..demo::settings(scene) };
        let (pause, ends) = demo::pause(scene, now);
        let choices = Choices::Memory(Chosen::from(&settings));
        Self { settings, pause, ends, ..Self::with(choices) }
    }

    /// The pause and what is chosen on the page are read here, at the last moment, so that a slow look cannot bring back one that was just
    /// changed.
    pub fn take(&mut self, look: Look, now: Seconds) {
        if look.settings.pause_file != self.settings.pause_file {
            self.pause = look.settings.pause_file.clone().map_or(PauseStore::Memory(None), PauseStore::File);
        }
        let Chosen { language, pause_while_playing } = self.choices.read().unwrap_or(Chosen::from(&self.settings));
        self.settings = Settings { language, pause_while_playing, ..look.settings };
        self.picture = look.picture;
        self.show_pause(now);
    }

    fn show_pause(&mut self, now: Seconds) {
        let pause = self.pause.read(now);
        self.picture.pause_ends = self.ends.of(pause.as_ref());
        self.picture.set_pause(pause);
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
        self.ends.set(until, ends);
        self.trouble = None;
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
        self.end_pause(now)?;
        if self.game != Game::None {
            self.game = Game::Refused;
        }
        Ok(())
    }

    fn end_pause(&mut self, now: Seconds) -> io::Result<()> {
        self.may_pause()?;
        self.pause.remove()?;
        self.ends.forget();
        self.trouble = None;
        self.show_pause(now);
        Ok(())
    }

    fn may_pause(&self) -> io::Result<()> {
        if self.settings.can_pause() { Ok(()) } else { Err(io::ErrorKind::PermissionDenied.into()) }
    }

    /// Told at every look whether a game runs. While one does there is a pause, which ends with the game. One that the person set is
    /// left alone, and so are the tests that they let go on during a game.
    pub fn play(&mut self, playing: bool, now: Seconds) {
        let pause = self.pause.read(now);
        let is_ours = self.ends.of(pause.as_ref()) == Ends::Game;
        self.game = match self.game {
            _ if !playing => Game::None,
            _ if is_ours => Game::Paused, // also after a new start of the program
            // It ran out, or somebody removed it.
            Game::Paused if pause.is_none() => Game::Refused,
            Game::Refused => Game::Refused,
            _ => Game::Runs,
        };
        let is_wanted = playing && self.settings.pause_while_playing && self.settings.can_pause();
        let (what, done) = if is_wanted && pause.is_none() && self.game == Game::Runs {
            ("pause", self.pause_until(now + LONGEST, Ends::Game, now).map(|()| Game::Paused))
        } else if is_ours && !is_wanted {
            ("resume", self.end_pause(now).map(|()| if playing { Game::Runs } else { Game::None }))
        } else {
            return;
        };
        match done {
            Ok(game) => self.game = game,
            Err(_) => self.trouble = Some(what),
        }
    }

    /// Before the program ends: nobody would be there to end the pause of a game.
    pub fn leave(&mut self, now: Seconds) {
        if self.ends.of(self.pause.read(now).as_ref()) == Ends::Game {
            let _ = self.end_pause(now);
        }
    }

    pub fn set_language(&mut self, language: Language) -> io::Result<()> {
        self.choices.set_language(language)?;
        self.settings.language = language;
        Ok(())
    }

    pub fn set_pause_while_playing(&mut self, on: bool) -> io::Result<()> {
        self.choices.set_pause_while_playing(on)?;
        self.settings.pause_while_playing = on;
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
