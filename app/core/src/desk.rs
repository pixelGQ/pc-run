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
/// The pause of a game reaches only so far ahead, and is written anew when so much of it is gone. So the tests go on by themselves when
/// this program is no longer there to end it.
const GAME: Seconds = 30 * 60;
const RENEWED: Seconds = 5 * 60;
/// During a game its pause takes the place of another one so long before the end of that: a few looks, and the time for which others
/// remember what they read in the file.
const SOON: Seconds = 45;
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
            let mut settings = Settings::load(file);
            if settings.is_unreadable() {
                // Until it is right again, a pause must stay in the person's hands.
                settings.pause_file.clone_from(&self.settings.pause_file);
                settings.pause_readers_installed = self.settings.pause_readers_installed;
            }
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
    choices: Choices,
    /// What failed while no page was there to say so: `pause` or `resume`.
    pub trouble: Option<&'static str>,
    /// The same for the pause of a game, as of the last look.
    game_trouble: Option<&'static str>,
    /// The game that ran at the last look, by its number, and for how long it has been running while the PC was awake.
    game: Option<u32>,
    played: Seconds,
    looked: Seconds,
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
        let (ends, trouble, game_trouble, game) = (Known::default(), None, None, None);
        Self { settings, picture, pause, ends, choices, trouble, game_trouble, game, played: 0, looked: 0 }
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
        let chosen = self.choices.read().unwrap_or(Chosen::from(&self.settings));
        let pause_while_playing = chosen.pause_while_playing.unwrap_or(self.settings.pause_while_playing);
        self.settings = Settings { language: chosen.language, pause_while_playing, ..look.settings };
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
        self.ends.set(Some((until, ends)));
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
        self.ends.refuse(self.game);
        Ok(())
    }

    fn end_pause(&mut self, now: Seconds) -> io::Result<()> {
        self.may_pause()?;
        self.pause.remove()?;
        self.ends.set(None);
        self.trouble = None;
        self.show_pause(now);
        Ok(())
    }

    pub fn trouble(&self) -> Option<&'static str> {
        self.trouble.or(self.game_trouble)
    }

    fn may_pause(&self) -> io::Result<()> {
        if self.settings.can_pause() { Ok(()) } else { Err(io::ErrorKind::PermissionDenied.into()) }
    }

    /// Told at every look which game runs. While one does there is a pause, which ends with the game. The person's own is left alone until
    /// it runs out, and so are the tests when they have let them go on during this game.
    pub fn play(&mut self, game: Option<u32>, now: Seconds) {
        // Looks are some seconds apart; a longer time between two of them the PC was asleep.
        let passed = (now - self.looked).clamp(0, 60);
        self.played = if game.is_some() && game == self.game { self.played + passed } else { 0 };
        (self.game, self.looked) = (game, now);
        let Ok(pause) = self.pause.look(now) else { return };
        let is_ours = self.ends.of(pause.as_ref()) == Ends::Game;

        // Its file is gone before its end: somebody has let the tests go on.
        let is_ended = pause.is_none() && self.ends.of_game().is_some_and(|until| now < until);
        if !is_ours {
            self.ends.forget_game();
        }
        let is_refused = game.is_some_and(|game| self.ends.is_refused(game)) || is_ended || self.played >= LONGEST;
        self.ends.refuse(game.filter(|_| is_refused));

        let is_wanted = game.is_some() && !is_refused && self.settings.pause_while_playing && self.settings.can_pause();
        let left = pause.map_or(0, |pause| pause.end() - now);
        let is_due = left <= if is_ours { GAME - RENEWED } else { SOON };
        let (what, done) = if is_wanted && is_due {
            ("pause", self.pause_until(now + GAME, Ends::Game, now))
        } else if is_ours && !is_wanted {
            ("resume", self.end_pause(now))
        } else {
            ("", Ok(()))
        };
        self.game_trouble = done.is_err().then_some(what);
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
