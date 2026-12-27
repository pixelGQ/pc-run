//! The one picture of everything: what the page shows and the icon says.

use crate::Seconds;
use crate::pause::Pause;
use crate::settings::{Connector, Project, Settings};
use crate::source::{Answer, Ended, Facts, Job, Memory, REMEMBERED, Share};
use queue_engine::history::Day;
use serde::Serialize;
use std::collections::{BTreeMap, BTreeSet};

/// So many ended jobs are remembered, only while the program runs.
const ENDED: usize = 300;
/// Of these the page lists the latest, and draws those of the last minutes.
const LAST: usize = 5;
const RECENT: Seconds = 20 * 60;

#[derive(Clone, Copy, Debug, Default, PartialEq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum Icon {
    #[default]
    Idle,
    Running,
    Paused,
}

/// What ends a pause. The file always holds a time; that another end is meant only this program knows.
#[derive(Clone, Copy, Debug, Default, PartialEq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum Ends {
    #[default]
    Time,
    /// The person, who goes on with the tests.
    Person,
}

#[derive(Clone, Debug, Default, PartialEq, Serialize)]
pub struct Picture {
    pub now: Seconds,
    pub icon: Icon,
    pub running: Vec<Job>,
    pub waiting: Vec<Job>,
    /// The latest first.
    pub last: Vec<Ended>,
    /// Those that ended a short time ago and whose beginning is known, the latest first.
    pub recent: Vec<Ended>,
    pub memory: Option<Shares>,
    /// Processors in use, in percent of all.
    pub busy: Option<u8>,
    /// What was seen since midnight; None in a program that keeps no history.
    pub today: Option<Day>,
    pub history: Option<Kept>,
    pub pause: Option<Pause>,
    pub pause_ends: Ends,
    pub can_pause: bool,
    /// Empty: the settings name none yet.
    pub sources: Vec<Connected>,
    /// Those named in the lists above and known from the settings.
    pub projects: BTreeMap<String, Project>,
}

/// Where the history lies, and whether it could be written.
#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct Kept {
    pub folder: String,
    pub works: bool,
}

/// One connector and how it answered.
#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct Connected {
    pub name: String,
    pub kind: &'static str,
    /// The folder or the address; two connectors never have the same.
    pub place: String,
    pub answer: Answer,
    pub unread: usize,
}

#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct Shares {
    pub total_mb: u64,
    pub own_mb: u64,
    pub free_mb: u64,
    pub tests: Vec<Share>,
}

impl Picture {
    pub fn set_pause(&mut self, pause: Option<Pause>) {
        self.pause = pause;
        self.icon = if self.pause.is_some() {
            Icon::Paused
        } else if self.running.is_empty() {
            Icon::Idle
        } else {
            Icon::Running
        };
    }
}

/// What the sources said, once each, in the order of the settings.
pub struct Reading {
    pub sources: Vec<(Connector, Facts)>,
    pub memory: Facts,
    pub today: Option<Day>,
}

/// Merges one reading after the other and notices which jobs have gone.
#[derive(Default)]
pub struct Board {
    /// The running jobs at the last answer, by the place of the source.
    ran: BTreeMap<String, Vec<Job>>,
    ended: Vec<Ended>,
}

impl Board {
    /// The picture has no pause yet; see `Picture::set_pause`.
    pub fn merge(&mut self, settings: &Settings, now: Seconds, reading: Reading) -> Picture {
        let Reading { mut sources, memory, today } = reading;
        for (connector, facts) in &mut sources {
            mark(&connector.kind.place(), facts);
        }
        self.ran.retain(|place, _| sources.iter().any(|(connector, _)| connector.kind.place() == *place));
        for (connector, facts) in &sources {
            let gone = self.gone(connector.kind.place(), facts, now);
            self.ended.extend(gone);
        }
        let mut picture = Picture { now, can_pause: settings.can_pause(), today, ..Picture::default() };
        picture.memory = memory.memory.map(|memory| shares(memory, &sources));
        for (Connector { name, kind }, facts) in sources {
            let Facts { answer, unread, running, waiting, .. } = facts;
            picture.sources.push(Connected { name, kind: kind.word(), place: kind.place(), answer, unread });
            picture.running.extend(running);
            picture.waiting.extend(waiting);
        }
        // The one that started first stands first. The waiting ones keep the order of their source.
        picture.running.sort_by_key(|job| job.since.unwrap_or(Seconds::MAX));
        self.tidy(&picture);
        picture.last = self.ended.iter().take(LAST).cloned().collect();
        let is_recent = |job: &&Ended| job.started.is_some() && now - job.at < RECENT;
        picture.recent = self.ended.iter().filter(is_recent).cloned().collect();
        picture.projects = named(&picture, settings);
        picture.set_pause(None);
        picture
    }

    /// Ends that the source tells, and jobs that ran before and are not to be found any more.
    /// A source that fails says nothing about its jobs.
    fn gone(&mut self, place: String, facts: &Facts, now: Seconds) -> Vec<Ended> {
        if facts.answer == Answer::Failed {
            return Vec::new();
        }
        let there = |id: &str| facts.running.iter().chain(&facts.waiting).any(|job| job.id == id);
        let told = |id: &str| facts.ended.iter().any(|job| job.id == id);
        let ran = self.ran.insert(place, facts.running.clone()).unwrap_or_default();
        let gone = ran.into_iter().filter(|job| !there(&job.id) && !told(&job.id)).map(|job| {
            let Job { id, project, title, work, detail, kind, since, .. } = job;
            Ended { id, project, title, work, detail, kind, at: now, started: since, ..Ended::default() }
        });
        facts.ended.iter().cloned().chain(gone).collect()
    }

    /// Each end once, as it was told last; none of a job that is back; the latest first.
    fn tidy(&mut self, picture: &Picture) {
        let open: BTreeSet<&str> = picture.running.iter().chain(&picture.waiting).map(|job| &*job.id).collect();
        let mut latest: BTreeMap<String, Ended> = BTreeMap::new();
        for job in self.ended.drain(..) {
            if !open.contains(&*job.id) && picture.now - job.at < REMEMBERED {
                latest.insert(job.id.clone(), job);
            }
        }
        self.ended.extend(latest.into_values());
        self.ended.sort_by_key(|job| std::cmp::Reverse(job.at));
        self.ended.truncate(ENDED);
    }
}

/// Numbers of jobs are only unique inside one source, and its line has nothing to do with that of another one.
fn mark(place: &str, facts: &mut Facts) {
    for (job, turn) in facts.waiting.iter_mut().zip(1..) {
        job.turn = Some(turn);
    }
    let jobs = facts.running.iter_mut().chain(&mut facts.waiting).map(|job| &mut job.id);
    for id in jobs.chain(facts.ended.iter_mut().map(|job| &mut job.id)) {
        *id = format!("{place}#{id}");
    }
}

/// Whose the memory is. Tests never hold more than is in use: a job that has just started has not taken its share yet.
fn shares(memory: Memory, sources: &[(Connector, Facts)]) -> Shares {
    let mut claims: BTreeMap<&str, u64> = BTreeMap::new();
    for share in sources.iter().flat_map(|(_, facts)| &facts.holds) {
        let sum = claims.entry(&share.project).or_default();
        *sum = sum.saturating_add(share.mb);
    }
    let used = memory.total_mb.saturating_sub(memory.free_mb);
    let wanted: u128 = claims.values().map(|mb| u128::from(*mb)).sum();
    let fitting = |mb: u64| {
        if wanted <= u128::from(used) { mb } else { (u128::from(mb) * u128::from(used) / wanted) as u64 }
    };
    let tests: Vec<Share> = claims
        .into_iter()
        .map(|(project, mb)| Share { project: project.into(), mb: fitting(mb) })
        .filter(|share| share.mb > 0)
        .collect();
    let own_mb = used - tests.iter().map(|share| share.mb).sum::<u64>();
    Shares { total_mb: memory.total_mb, own_mb, free_mb: memory.free_mb, tests }
}

fn named(picture: &Picture, settings: &Settings) -> BTreeMap<String, Project> {
    let jobs = picture.running.iter().chain(&picture.waiting).map(|job| &job.project);
    let ended = picture.last.iter().chain(&picture.recent).map(|job| &job.project);
    let shares = picture.memory.iter().flat_map(|memory| &memory.tests).map(|share| &share.project);
    let today = picture.today.iter().flat_map(|day| &day.projects).map(|one| &one.project);
    jobs.chain(ended)
        .chain(shares)
        .chain(today)
        .filter_map(|key| Some((key.clone(), settings.projects.get(key)?.clone())))
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::demo;
    use crate::settings::Kind;
    use crate::source::Outcome;
    use crate::source::Source;
    use crate::source::made_up::{MadeUp, Part, Scene};
    use queue_engine::ticket::Kind as JobKind;

    fn job(id: &str, since: Seconds) -> Job {
        Job { id: id.into(), project: "shop".into(), title: format!("job {id}"), since: Some(since), ..Job::default() }
    }

    fn on(running: Vec<Job>, waiting: Vec<Job>) -> Facts {
        Facts { running, waiting, ..Facts::only(Answer::On) }
    }

    fn connector(folder: &str) -> Connector {
        Connector { name: folder.into(), kind: Kind::Status { folder: folder.into() } }
    }

    fn merge(board: &mut Board, now: Seconds, facts: Vec<Facts>) -> Picture {
        let sources = facts.into_iter().enumerate().map(|(n, facts)| (connector(["a", "b", "c"][n]), facts)).collect();
        board.merge(&Settings::default(), now, Reading { sources, memory: Facts::only(Answer::Failed), today: None })
    }

    fn ids(jobs: &[Job]) -> Vec<&str> {
        jobs.iter().map(|job| &*job.id).collect()
    }

    #[test]
    fn many_sources_make_one_list() {
        let facts = vec![
            on(vec![job("1", 50)], vec![job("2", 60), job("3", 70)]),
            on(vec![job("1", 40)], vec![job("2", 10)]),
            Facts::only(Answer::Off),
        ];
        let picture = merge(&mut Board::default(), 100, facts);
        assert_eq!(ids(&picture.running), ["b#1", "a#1"]);
        assert_eq!(ids(&picture.waiting), ["a#2", "a#3", "b#2"]);
        assert_eq!(picture.waiting.iter().map(|job| job.turn).collect::<Vec<_>>(), [Some(1), Some(2), Some(1)]);
        assert_eq!(
            picture.sources.iter().map(|one| one.answer).collect::<Vec<_>>(),
            [Answer::On, Answer::On, Answer::Off]
        );
        assert_eq!(picture.icon, Icon::Running);
        assert!(picture.memory.is_none());
        let nothing = merge(&mut Board::default(), 100, vec![]);
        assert!(nothing.sources.is_empty() && nothing.icon == Icon::Idle);
    }

    #[test]
    fn a_job_that_left_is_among_the_last() {
        let mut board = Board::default();
        merge(&mut board, 100, vec![on(vec![job("1", 50), job("2", 50)], vec![])]);
        // Failing says nothing; going back to wait is no end.
        assert!(merge(&mut board, 110, vec![Facts::only(Answer::Failed)]).last.is_empty());
        let picture = merge(&mut board, 120, vec![on(vec![], vec![job("2", 50)])]);
        assert_eq!(picture.last.len(), 1);
        assert_eq!((&*picture.last[0].id, picture.last[0].at, picture.last[0].result), ("a#1", 120, Outcome::Unknown));
        assert_eq!(picture.icon, Icon::Idle);
        // A file that was away for a moment: the job is back, so it did not end.
        assert!(merge(&mut board, 130, vec![on(vec![job("1", 50)], vec![])]).last.is_empty());
        // Turned off: whatever ran there is over.
        assert_eq!(merge(&mut board, 140, vec![Facts::only(Answer::Off)]).last.len(), 1);
        assert_eq!(merge(&mut board, 139 + REMEMBERED, vec![]).last.len(), 1);
        assert!(merge(&mut board, 140 + REMEMBERED, vec![]).last.is_empty());
    }

    #[test]
    fn the_last_minutes_have_a_beginning_and_an_end() {
        let mut board = Board::default();
        let ended = |id: &str, at: Seconds, started| Ended { id: id.into(), at, started, ..Ended::default() };
        let told = vec![ended("old", 1000, Some(900)), ended("unknown", 2000, None), ended("told", 2100, Some(1000))];
        let facts = |running| Facts { ended: told.clone(), ..on(running, vec![]) };
        merge(&mut board, 2190, vec![facts(vec![Job { kind: JobKind::Check, ..job("1", 1500) }])]);
        let picture = merge(&mut board, 2200, vec![facts(vec![])]);
        let times: Vec<_> = picture.recent.iter().map(|job| (&*job.id, job.started, job.at)).collect();
        assert_eq!(times, [("a#1", Some(1500), 2200), ("a#told", Some(1000), 2100)]);
        assert_eq!((picture.recent[0].kind, picture.last.len()), (JobKind::Check, 4));
        assert_eq!(merge(&mut board, 2100 + RECENT, vec![facts(vec![])]).recent.len(), 1);
    }

    #[test]
    fn a_told_result_counts_and_only_the_latest_stay() {
        let mut board = Board::default();
        merge(&mut board, 100, vec![on(vec![job("1", 50)], vec![])]);
        let ended =
            |id: &str, at, result| Ended { id: id.into(), project: "shop".into(), at, result, ..Ended::default() };
        let told = |result| Facts {
            ended: (1..=8).map(|n| ended(&n.to_string(), n, result)).collect(),
            ..Facts::only(Answer::On)
        };
        merge(&mut board, 110, vec![told(Outcome::Lost)]);
        let last = merge(&mut board, 120, vec![told(Outcome::Passed)]).last;
        assert_eq!(last.iter().map(|job| job.at).collect::<Vec<_>>(), [8, 7, 6, 5, 4]);
        assert!(last.iter().all(|job| job.result == Outcome::Passed));
    }

    #[test]
    fn memory_is_shared_out() {
        let memory = Memory { total_mb: 32_000, free_mb: 6000 };
        let share = |project: &str, mb| Share { project: project.into(), mb };
        let holds = |holds: Vec<Share>| (connector("a"), Facts { holds, ..Facts::default() });
        let split = shares(
            memory,
            &[
                holds(vec![share("a", 5000), share("b", 500)]),
                holds(vec![share("a", 1000)]),
                holds(vec![share("b", 500)]),
            ],
        );
        assert_eq!(split.tests, [share("a", 6000), share("b", 1000)]);
        assert_eq!((split.own_mb, split.free_mb), (19_000, 6000));
        // More is promised than in use.
        let split = shares(memory, &[holds(vec![share("a", 39_000), share("b", 13_000)])]);
        assert_eq!(split.tests, [share("a", 19_500), share("b", 6500)]);
        assert_eq!(split.own_mb, 0);
        let split = shares(memory, &[holds(vec![share("a", u64::MAX), share("a", u64::MAX)])]);
        assert!(split.tests[0].mb <= 26_000);
    }

    #[test]
    fn a_pause_wins_the_icon() {
        let mut picture = merge(&mut Board::default(), 100, vec![on(vec![job("1", 50)], vec![])]);
        picture.set_pause(Some(Pause::new(100, None, false)));
        assert_eq!(picture.icon, Icon::Paused);
        picture.set_pause(None);
        assert_eq!(picture.icon, Icon::Running);
    }

    #[test]
    fn only_known_projects_are_named() {
        let settings = Settings::parse(include_str!("../../settings.example.json"));
        let sources = demo::settings(Scene::Running).sources;
        let reading = demo::sources(Scene::Running, 1000).into_iter().map(|mut source| source.read(1000));
        let reading = Reading {
            sources: sources.into_iter().zip(reading).collect(),
            memory: MadeUp::new(Scene::Running, Part::Memory, 0).read(0),
            today: None,
        };
        let picture = Board::default().merge(&settings, 1000, reading);
        assert_eq!(picture.projects.keys().collect::<Vec<_>>(), ["blog", "shop"]);
        assert_eq!(picture.running.len(), 3);
        assert_eq!(picture.memory.unwrap().tests.len(), 3);
    }
}
