//! What ends a pause that this program began. The pause file always holds a time; that the person or a game is meant stands in a small
//! file of the program's own, beside that same time, so that it is still known after a new start of the program.

use crate::pause::Pause;
use crate::{Seconds, files, utc};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use std::fs;
use std::path::PathBuf;

#[derive(Clone, Copy, Debug, Default, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Ends {
    /// The time in the file.
    #[default]
    Time,
    /// The person, who goes on with the tests.
    Person,
    /// The end of the game.
    Game,
}

/// Kept in the program's own file.
#[derive(Default)]
pub struct Known {
    /// None in the demo.
    file: Option<PathBuf>,
    /// It counts for the pause with this end, and for no other.
    pause: Option<(Seconds, Ends)>,
    /// The game during which the tests go on, because its pause was ended before it.
    refused: Option<u32>,
}

impl Known {
    pub fn load(file: PathBuf) -> Self {
        let text = fs::read_to_string(&file).unwrap_or_default();
        let kept: Value = serde_json::from_str(&text).unwrap_or_default();
        let until = kept["until"].as_str().and_then(utc::parse);
        let refused = kept["refused"].as_u64().and_then(|game| game.try_into().ok());
        Self { file: Some(file), pause: until.zip(Ends::deserialize(&kept["ends"]).ok()), refused }
    }

    pub fn made_up(until: Seconds, ends: Ends) -> Self {
        Self { pause: Some((until, ends)), ..Self::default() }
    }

    pub fn of(&self, pause: Option<&Pause>) -> Ends {
        let until = pause.and_then(|pause| pause.until);
        self.pause.filter(|(time, _)| Some(*time) == until).map_or(Ends::Time, |(_, ends)| ends)
    }

    /// The end that the pause of a game has in the file.
    pub fn of_game(&self) -> Option<Seconds> {
        self.pause.filter(|(_, ends)| *ends == Ends::Game).map(|(until, _)| until)
    }

    pub fn forget_game(&mut self) {
        self.keep(self.pause.filter(|(_, ends)| *ends != Ends::Game), self.refused);
    }

    pub fn is_refused(&self, game: u32) -> bool {
        self.refused == Some(game)
    }

    pub fn set(&mut self, pause: Option<(Seconds, Ends)>) {
        self.keep(pause.filter(|(_, ends)| *ends != Ends::Time), self.refused);
    }

    pub fn refuse(&mut self, game: Option<u32>) {
        self.keep(self.pause, game);
    }

    /// Trouble with the file is none: only a new start of the program would not know it.
    fn keep(&mut self, pause: Option<(Seconds, Ends)>, refused: Option<u32>) {
        if (pause, refused) == (self.pause, self.refused) {
            return;
        }
        (self.pause, self.refused) = (pause, refused);
        let Some(file) = &self.file else { return };
        let (until, ends) = pause.unzip();
        let until = until.and_then(|until| utc::format(until).ok());
        let _ = if until.is_none() && refused.is_none() {
            files::remove(file)
        } else {
            files::replace(file, &format!("{}\n", json!({ "until": until, "ends": ends, "refused": refused })))
        };
    }
}
