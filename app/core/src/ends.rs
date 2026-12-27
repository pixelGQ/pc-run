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

/// It counts for the pause with this end, and for no other.
#[derive(Default)]
pub struct Known {
    /// None in the demo.
    file: Option<PathBuf>,
    pause: Option<(Seconds, Ends)>,
}

impl Known {
    pub fn load(file: PathBuf) -> Self {
        let pause = fs::read_to_string(&file).ok().and_then(|text| parse(&text));
        Self { file: Some(file), pause }
    }

    pub fn made_up(until: Seconds, ends: Ends) -> Self {
        Self { file: None, pause: Some((until, ends)) }
    }

    pub fn of(&self, pause: Option<&Pause>) -> Ends {
        let until = pause.and_then(|pause| pause.until);
        self.pause.filter(|(time, _)| Some(*time) == until).map_or(Ends::Time, |(_, ends)| ends)
    }

    /// Trouble with the file is none: only a new start of the program would not know it.
    pub fn set(&mut self, until: Seconds, ends: Ends) {
        if ends == Ends::Time {
            return self.forget();
        }
        self.pause = Some((until, ends));
        if let (Some(file), Ok(time)) = (&self.file, utc::format(until)) {
            let _ = files::replace(file, &format!("{}\n", json!({ "until": time, "ends": ends })));
        }
    }

    pub fn forget(&mut self) {
        self.pause = None;
        if let Some(file) = &self.file {
            let _ = files::remove(file);
        }
    }
}

fn parse(text: &str) -> Option<(Seconds, Ends)> {
    let file: Value = serde_json::from_str(text).ok()?;
    Some((utc::parse(file.get("until")?.as_str()?)?, Ends::deserialize(file.get("ends")?).ok()?))
}
