//! Made-up facts, for the demo, the pictures and the tests.

use super::{Answer, Ended, Facts, Job, Memory, Outcome, Share, Source};
use crate::Seconds;
use crate::pause::Pause;
use queue_engine::ticket::Why;

/// Everything the page can look like.
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Scene {
    Running,
    /// Paused, nothing runs any more.
    Paused,
    /// The same, until the person goes on.
    Open,
    /// The same, until the game ends.
    Playing,
    /// Paused, the jobs that ran are being waited for.
    Finishing,
    Idle,
    /// Connected, but there was no job yet.
    Fresh,
    /// The queue does not answer.
    Silent,
    /// Long lists and hostile texts.
    Crowded,
    /// The first start: the settings name no source.
    Welcome,
}

impl Scene {
    pub const ALL: [(Self, &str); 10] = [
        (Self::Running, "running"),
        (Self::Paused, "paused"),
        (Self::Open, "open"),
        (Self::Playing, "playing"),
        (Self::Finishing, "finishing"),
        (Self::Idle, "idle"),
        (Self::Fresh, "fresh"),
        (Self::Silent, "silent"),
        (Self::Crowded, "crowded"),
        (Self::Welcome, "welcome"),
    ];

    pub fn named(name: &str) -> Option<Self> {
        Self::ALL.iter().find(|(_, own)| *own == name).map(|(scene, _)| *scene)
    }

    pub fn pause(self, now: Seconds) -> Option<Pause> {
        match self {
            Self::Paused => Some(Pause::new(now - 11 * 60, Some(60), false)),
            Self::Open | Self::Playing => Some(Pause::new(now - 11 * 60, Some(12 * 60), false)),
            Self::Finishing => Some(Pause::new(now - 20, Some(60), false)),
            _ => None,
        }
    }
}

#[derive(Clone, Copy, PartialEq)]
pub enum Part {
    Queue,
    Machine,
    Memory,
}

pub struct MadeUp {
    scene: Scene,
    part: Part,
    start: Seconds,
}

impl MadeUp {
    pub fn new(scene: Scene, part: Part, start: Seconds) -> Self {
        Self { scene, part, start }
    }

    /// `seconds` is the age at the start of the demo.
    fn job(&self, project: &str, title: &str, detail: &str, seconds: Seconds, usual_minutes: u32) -> Job {
        Job {
            id: format!("{project}/{title}/{detail}"),
            project: project.into(),
            title: title.into(),
            detail: detail.into(),
            since: Some(self.start - seconds),
            expected: Some(usual_minutes * 60),
            ..Job::default()
        }
    }

    fn ended(&self, project: &str, title: &str, detail: &str, minutes: Seconds, result: Outcome) -> Ended {
        Ended {
            id: format!("{project}/{title}/{minutes}"),
            project: project.into(),
            title: title.into(),
            detail: detail.into(),
            at: self.start - minutes * 60,
            started: Some(self.start - (minutes + 3 + minutes % 4) * 60),
            result,
            ..Ended::default()
        }
    }

    /// What has ended in the last minutes, for the timetable.
    fn before(&self) -> Vec<Ended> {
        vec![
            self.ended("shop", "Backend tests", "cart", 2, Outcome::Passed),
            self.ended("blog", "Type check", "search", 5, Outcome::Passed),
            self.ended("notes", "Pictures", "editor", 9, Outcome::Failed),
            self.ended("maps", "Site build", "front page", 13, Outcome::Passed),
            self.ended("shop", "All tests", "PR 201", 16, Outcome::Unknown),
        ]
    }

    fn queue(&self) -> Facts {
        let share = |project: &str, mb| Share { project: project.into(), mb };
        let mut facts = Facts::only(Answer::On);
        match self.scene {
            Scene::Running => {
                facts.running = vec![
                    self.job("shop", "All tests", "checkout, PR 204", 192, 5),
                    self.job("blog", "Backend tests", "comments", 48, 2),
                ];
                facts.waiting = vec![
                    self.job("blog", "All tests", "PR 683", 960, 6).waits_for(Why::Check, None, true),
                    self.job("notes", "Windows installer", "version 0.1.1", 60, 9).waits_for(Why::Turn, None, false),
                    self.job("shop", "Type check", "left column", 100, 1).waits_for(Why::Processors, Some(15), false),
                    self.job("maps", "Site build", "front page", 45, 1).waits_for(Why::Turn, None, false),
                    self.job("blog", "Backend tests", "search", 30, 2).waits_for(Why::Tree, None, false),
                    self.job("shop", "Pictures", "cart", 5, 1).waits_for(Why::Turn, None, false),
                ];
                facts.ended = self.before();
                facts.holds = vec![share("shop", 12_000), share("blog", 1400)];
            }
            Scene::Paused | Scene::Open | Scene::Playing => {
                facts.ended = self.before().into_iter().map(|job| Ended { at: job.at - 300, ..job }).collect();
                facts.waiting = vec![
                    self.job("blog", "All tests", "PR 683", 720, 6),
                    self.job("notes", "Windows installer", "version 0.1.1", 540, 9),
                    self.job("shop", "Type check", "left column", 240, 1),
                    self.job("maps", "Site build", "front page", 60, 1),
                ];
            }
            Scene::Finishing => {
                facts.running = vec![self.job("shop", "All tests", "checkout, PR 204", 192, 5)];
                facts.waiting = vec![self.job("blog", "All tests", "PR 683", 720, 6)];
                facts.ended = self.before();
                facts.holds = vec![share("shop", 12_000)];
            }
            Scene::Idle => facts.ended = self.before(),
            Scene::Fresh | Scene::Welcome => {}
            Scene::Silent => facts.answer = Answer::Failed,
            Scene::Crowded => {
                let long =
                    "A title that is much longer than the line in which it has to stand, and then some more words";
                facts.running = vec![
                    self.job("shop", long, long, 36_000, 5),
                    self.job("unknown-project", "<b>Not markup</b><img src=x onerror=alert(1)>", "\"&amp;'", 7, 1),
                    Job {
                        expected: None,
                        limit: Some(420),
                        ..self.job("blog", "Over its time", "limit 7 min", 900, 0)
                    },
                    Job { expected: None, since: None, ..self.job("maps", "Start unknown", "", 0, 0) },
                ];
                let job = |n| self.job("notes", &format!("Waiting job {n}"), long, n * 90, 3);
                facts.waiting = (1..=12).map(|n| job(n).waits_for(Why::Kept, Some(n * 600), n > 6)).collect();
                facts.ended = vec![
                    self.ended("blog", "Backend tests", "comments", 4, Outcome::Lost),
                    self.ended("shop", "All tests", "checkout, PR 204", 9, Outcome::Stopped),
                ];
                facts.unread = 2;
                facts.holds = vec![share("shop", 40_000), share("unknown-project", 3000)];
            }
        }
        facts
    }

    fn machine(&self) -> Facts {
        if self.scene != Scene::Running {
            return Facts::only(Answer::Off);
        }
        Facts {
            running: vec![self.job("maps", "Site build", "front page", 9, 1)],
            holds: vec![Share { project: "maps".into(), mb: 1800 }],
            ..Facts::only(Answer::On)
        }
    }

    fn memory(&self) -> Facts {
        let free_mb = match self.scene {
            Scene::Running => 5900,
            Scene::Paused | Scene::Open | Scene::Playing => 8200,
            Scene::Finishing | Scene::Crowded => 900,
            Scene::Idle | Scene::Fresh | Scene::Silent | Scene::Welcome => 21_500,
        };
        Facts { memory: Some(Memory { total_mb: 32_600, free_mb }), ..Facts::only(Answer::On) }
    }
}

impl Job {
    fn waits_for(self, why: Why, starts_in: Option<Seconds>, late: bool) -> Self {
        Self { why: Some(why), starts_in, late, ..self }
    }
}

impl Source for MadeUp {
    fn read(&mut self, _now: Seconds) -> Facts {
        match self.part {
            Part::Queue => self.queue(),
            Part::Machine => self.machine(),
            Part::Memory => self.memory(),
        }
    }
}
