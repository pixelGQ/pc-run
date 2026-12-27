//! Follows every job from its arrival to its end, says why each one waits, writes the history, and notes beside each real
//! start what the rules would have done. It changes nothing: whoever starts jobs today does not know that it is there.
//!
//! What it sees are single looks, some seconds apart. A job that came and went between two of them is only known when its source
//! tells about it, and times are as exact as the looks.

use crate::clock::Zone;
use crate::settings::{Connector, Kind as SourceKind};
use crate::source::work::Kind as Work;
use crate::source::{Answer, Ended, Facts, Job, Memory, Outcome, Room};
use crate::{Seconds, text};
use queue_engine::history::{Day, End, Judged, Line, Lost, Moment, Record, day};
use queue_engine::journal::Journal;
use queue_engine::rules::{self, Limits, Owes, Pc, Start, State, Used, decide};
use queue_engine::ticket::{Kind, Ticket, Why};
use std::collections::{BTreeMap, BTreeSet};

/// Between two looks further apart than this, the PC slept or the program stood still: that time belongs to nobody.
const BLIND: Seconds = 90;
/// An end that nobody told is only written after this time: the job may come back into the line.
const SETTLED: Seconds = 130;
const MOMENT: Seconds = 60;
/// A row of full checks is over after so long without one.
const ROW: Seconds = 60;
/// So much earlier than its real start the rules have to start a job before it is worth a note.
const EARLIER: Seconds = 15;
/// What a job with a machine of its own usually takes, from so many of the last ones.
const USUAL_OF: usize = 9;
/// Times from a source wander a little. A job whose start is later than this has begun again between two looks.
const SAME_START: Seconds = 5;
/// Reading back the history at the start.
const DAYS_BACK: Seconds = 2;
/// The latest ones are enough, and whatever a source says, the memory has an end.
const RECORDS: usize = 5000;
/// New jobs of one source: so many at once, then so many a minute, several times what a busy day brings. More are shown but not
/// followed, so that a source gone wild fills neither the memory nor the day's file.
const NEW_AT_ONCE: f64 = 200.0;
const NEW_A_MINUTE: f64 = 5.0;

/// What is known about the PC at one look, besides the jobs.
#[derive(Clone, Copy, Debug, Default)]
pub struct Around {
    pub memory: Option<Memory>,
    /// Processors in use.
    pub busy: Option<f64>,
    pub paused: bool,
}

pub struct Watch {
    journal: Journal,
    zone: Zone,
    limits: Limits,
    /// None before the first look.
    last: Option<Seconds>,
    tracks: Vec<Track>,
    /// Over and written, back to yesterday.
    records: Vec<Record>,
    /// Ends that are known already, told or written without a word. An end that is told late, after a machine was off for long, must
    /// not become a second job.
    told: BTreeSet<Key>,
    /// So many new jobs each source may still bring.
    room_for_new: BTreeMap<String, f64>,
    /// The latest end in the history when the program started: what was told before is in it.
    read_until: Seconds,
    /// The state of each line at the last look, to judge the starts since then.
    before: BTreeMap<String, Before>,
    owes: BTreeMap<String, Owes>,
    checks_in_a_row: u32,
    last_check: Seconds,
    last_moment: Seconds,
    first_moment: Option<Seconds>,
    works: bool,
}

struct Before {
    state: State,
    /// Whether it is the line of small jobs.
    small: bool,
}

/// The place of a source and the number of a job in it.
type Key = (String, String);

struct Track {
    key: Key,
    job: Job,
    /// It stands in a line that the rules know, not in one of its own.
    ruled: bool,
    came: Option<Seconds>,
    started: Option<Seconds>,
    again: u32,
    waited_for: BTreeMap<Why, Seconds>,
    rules: Option<Judged>,
    rules_start: Option<Seconds>,
    /// Since when the rules see it as the next small one and find no room for it.
    stuck: Option<Seconds>,
    over: Option<Over>,
}

#[derive(Clone, Copy)]
struct Over {
    at: Seconds,
    end: End,
    lost: Option<Lost>,
    /// Somebody said so; else it may come back.
    told: bool,
}

impl Track {
    fn new(key: Key, job: Job) -> Self {
        Self {
            key,
            job,
            ruled: false,
            came: None,
            started: None,
            again: 0,
            waited_for: BTreeMap::new(),
            rules: None,
            rules_start: None,
            stuck: None,
            over: None,
        }
    }

    fn is_open(&self) -> bool {
        self.over.is_none()
    }

    fn runs(&self) -> bool {
        self.is_open() && self.started.is_some()
    }

    fn waits(&self) -> bool {
        self.is_open() && self.started.is_none()
    }

    fn ticket(&self, now: Seconds, limits: &Limits, usual: Option<Seconds>) -> Ticket {
        let job = &self.job;
        Ticket {
            id: self.key.1.clone(),
            kind: job.kind,
            project: job.project.clone(),
            tree: job.detail.clone(),
            way: job.way,
            waits_s: self.came.map_or(0, |came| (self.started.unwrap_or(now) - came).max(0)),
            pause_s: job.paused,
            mb: job.mb.unwrap_or(limits.mb_of_a_new_command),
            processors: job.processors.unwrap_or(limits.processors_of_a_new_command),
            usual_s: job.expected.map(Seconds::from).or(usual),
            for_s: self.started.map_or(0, |started| (now - started).max(0)),
            no_room_s: self.stuck.map_or(0, |stuck| (now - stuck).max(0)),
            ..Ticket::default()
        }
    }

    /// As it would stand in the history if it ended now.
    fn record(&self, now: Seconds) -> Record {
        let (job, over) = (&self.job, self.over);
        let work = job.work.as_ref().map(|work| {
            // The kind as the page calls it. Of a command nothing else: only a script's file is surely a name.
            let kind = serde_json::to_value(work.kind).ok().and_then(|kind| kind.as_str().map(String::from));
            let name = if work.kind == Work::Script { &*work.name } else { "" };
            text::clean(&format!("{} {name}", kind.unwrap_or_default()), 60)
        });
        let early = |time: &Seconds| self.started.is_none_or(|started| started - time >= EARLIER);
        Record {
            project: job.project.clone(),
            tree: job.detail.clone(),
            work: work.unwrap_or_default(),
            kind: job.kind,
            way: job.way,
            came: self.came,
            started: self.started,
            ended: over.map_or(now, |over| over.at),
            again: self.again,
            end: over.map_or(End::Unknown, |over| over.end),
            lost: over.and_then(|over| over.lost),
            mb: job.mb,
            processors: job.processors,
            waited_for: self.waited_for.clone(),
            rules: self.rules.clone(),
            rules_start: self.rules_start.filter(early),
        }
    }
}

impl Watch {
    pub fn new(journal: Journal, now: Seconds, zone: Zone) -> Self {
        let mut watch = Self {
            journal,
            zone,
            limits: Limits::default(),
            last: None,
            tracks: Vec::new(),
            records: Vec::new(),
            told: BTreeSet::new(),
            room_for_new: BTreeMap::new(),
            read_until: 0,
            before: BTreeMap::new(),
            owes: BTreeMap::new(),
            checks_in_a_row: 0,
            last_check: 0,
            last_moment: 0,
            first_moment: None,
            works: true,
        };
        let midnight = zone.midnight(now);
        for back in (0..=DAYS_BACK).rev() {
            for line in watch.journal.read(&zone.date(now - back * 24 * 3600)) {
                match line {
                    Line::Job(record) => {
                        watch.read_until = watch.read_until.max(record.ended);
                        watch.records.push(record);
                    }
                    Line::Pc(moment) if moment.at >= midnight => {
                        watch.first_moment.get_or_insert(moment.at);
                    }
                    Line::Pc(_) => {}
                }
            }
        }
        watch.keep_the_latest();
        watch
    }

    /// Whether the last lines could be written.
    pub fn works(&self) -> bool {
        self.works
    }

    pub fn folder(&self) -> String {
        self.journal.folder().display().to_string()
    }

    /// One look: takes in what the sources said and adds what they do not know: how long a large job usually takes, and what the
    /// waiting ones wait for.
    pub fn see(&mut self, now: Seconds, zone: Zone, sources: &mut [(Connector, Facts)], around: Around) -> Day {
        let step = self.last.map_or(Seconds::MAX, |last| now - last);
        let blind = !(0..=BLIND).contains(&step);
        let seen = self.last.filter(|_| !blind);
        let new_day = self.last.is_some_and(|last| zone.midnight(last) != zone.midnight(now));
        (self.last, self.zone) = (Some(now), zone);
        if new_day {
            self.first_moment = None;
        }
        for (connector, facts) in sources.iter().filter(|(_, facts)| facts.answer != Answer::Failed) {
            let place = connector.kind.place();
            let room = self.room_for_new.entry(place.clone()).or_insert(NEW_AT_ONCE);
            *room = (*room + step.clamp(0, 3600) as f64 * NEW_A_MINUTE / 60.0).min(NEW_AT_ONCE);
            let started = self.take_in(&place, facts, now, seen);
            let ruled = !matches!(connector.kind, SourceKind::Status { .. });
            self.tracks.iter_mut().filter(|track| track.key.0 == place).for_each(|track| track.ruled = ruled);
            self.count_checks(&place, &started);
            if !blind {
                self.judge(&place, &started);
            }
        }
        self.end_row(now);
        let mut lines = self.settle(now);
        for (connector, facts) in sources.iter_mut() {
            if facts.answer == Answer::On {
                self.explain(connector, facts, now, if blind { 0 } else { step }, around);
            }
        }
        if !(0..MOMENT).contains(&(now - self.last_moment)) {
            self.last_moment = now;
            self.first_moment.get_or_insert(now);
            lines.push(Line::Pc(self.moment(now, around)));
        }
        // A look without a line says nothing about it.
        if !lines.is_empty() {
            self.works = self.journal.add(&zone.date(now), &lines).unwrap_or(false);
        }
        self.day(now)
    }

    /// Those that started since the last look, which was at `seen` unless it is too long ago.
    fn take_in(&mut self, place: &str, facts: &Facts, now: Seconds, seen: Option<Seconds>) -> Vec<String> {
        for ended in &facts.ended {
            self.take_end(place, ended);
        }
        // While the source is off it repeats nothing, and afterwards it tells the same ends again.
        if facts.answer == Answer::On {
            self.told.retain(|(at, id)| at != place || facts.ended.iter().any(|ended| ended.id == *id));
        }
        let mut started = Vec::new();
        for (jobs, runs) in [(&facts.running, true), (&facts.waiting, false)] {
            for job in jobs {
                let key = (place.to_string(), job.id.clone());
                if self.told.contains(&key) {
                    continue;
                }
                let Some(track) = self.follow(key, job) else { continue };
                let is_later = |start: Seconds| job.since.is_some_and(|since| since - start > SAME_START);
                if runs && track.started.is_some_and(is_later) {
                    track.again += 1;
                    track.started = job.since;
                } else if runs && track.started.is_none() {
                    let start = job.since.unwrap_or(now);
                    // It was not in the line at the last look, so it came and started since then.
                    let at_once = seen.is_some_and(|seen| start >= seen).then_some(start);
                    track.started = Some(start);
                    track.came = track.came.or(job.came).or(at_once);
                    started.push(job.id.clone());
                } else if !runs {
                    if track.started.take().is_some() {
                        track.again += 1;
                    }
                    track.came = track.came.or(Some(job.since.unwrap_or(now)));
                }
            }
        }
        self.miss(place, facts, now, seen.is_none());
        started
    }

    /// None for a new one when its source has brought too many.
    fn follow(&mut self, key: Key, job: &Job) -> Option<&mut Track> {
        let known = self.tracks.iter().position(|track| track.key == key);
        if known.is_none() {
            self.take_room(&key.0)?;
            self.tracks.push(Track::new(key, job.clone()));
        }
        let at = known.unwrap_or(self.tracks.len() - 1);
        let track = &mut self.tracks[at];
        track.over = None; // it is back
        // Arrivals wander by a second from look to look; the first one stays, and so does the time it spent in a pause.
        track.job = Job { paused: job.paused.max(track.job.paused), ..job.clone() };
        Some(track)
    }

    fn take_room(&mut self, place: &str) -> Option<()> {
        let room = self.room_for_new.get_mut(place).filter(|room| **room >= 1.0)?;
        *room -= 1.0;
        Some(())
    }

    fn take_end(&mut self, place: &str, ended: &Ended) {
        let key = (place.to_string(), ended.id.clone());
        if self.told.contains(&key) {
            return;
        }
        let (end, lost) = match ended.result {
            Outcome::Passed => (End::Passed, None),
            Outcome::Failed => (End::Failed, None),
            Outcome::Stopped => (End::Stopped, None),
            Outcome::NoResult => (End::NoResult, Some(ended.lost.unwrap_or(Lost::Other))),
            Outcome::Lost => (End::NoResult, Some(Lost::Silent)),
            Outcome::Unknown => (End::Unknown, None),
        };
        let over = Some(Over { at: ended.at, end, lost, told: true });
        if let Some(track) = self.tracks.iter_mut().find(|track| track.key == key) {
            track.over = over;
            track.started = track.started.or(ended.started);
            track.came = track.came.or(ended.came);
        } else if ended.at > self.read_until && self.take_room(place).is_some() {
            let Ended { id, project, title, work, detail, .. } = ended.clone();
            let job = Job { id, project, title, work, detail, ..Job::default() };
            let track = Track { came: ended.came, started: ended.started, over, ..Track::new(key.clone(), job) };
            self.tracks.push(track);
        }
        self.told.insert(key);
    }

    /// Jobs that were there and are not any more, and nobody said how they ended.
    fn miss(&mut self, place: &str, facts: &Facts, now: Seconds, blind: bool) {
        let there: BTreeSet<&str> = facts.running.iter().chain(&facts.waiting).map(|job| &*job.id).collect();
        let is_gone = |track: &Track| track.is_open() && track.key.0 == place && !there.contains(&*track.key.1);
        // A machine that goes off by itself has no jobs left, or one that has just ended.
        let ran = self.tracks.iter().filter(|track| is_gone(track) && track.started.is_some()).count();
        let machine_died = facts.answer == Answer::Off && ran > 1;
        for track in self.tracks.iter_mut().filter(|track| is_gone(track)) {
            let is_over_time = |limit: u32| track.started.is_some_and(|started| now - started >= limit.into());
            let (end, lost) = if facts.stopped.contains(&track.key.1) {
                (End::Stopped, None)
            } else if track.started.is_none() {
                // A small job from any place in the line may have started and ended between two looks.
                let unsure = track.job.kind.is_small() || blind || facts.answer == Answer::Off;
                if unsure { (End::Unknown, None) } else { (End::NoResult, Some(Lost::Left)) }
            } else if track.job.dead {
                (End::NoResult, Some(Lost::Died))
            } else if machine_died {
                (End::NoResult, Some(Lost::Machine))
            } else if track.job.limit.is_some_and(is_over_time) && !blind {
                (End::NoResult, Some(Lost::Time))
            } else {
                (End::Unknown, None)
            };
            track.over = Some(Over { at: now, end, lost, told: false });
        }
    }

    /// Notes beside each start whether the rules, asked just before it, would have started the same job.
    fn judge(&mut self, place: &str, started: &[String]) {
        let Some(Before { mut state, small }) = self.before.remove(place) else { return };
        let started: Vec<&String> =
            started.iter().filter(|id| state.waiting.iter().any(|job| job.id == **id)).collect();
        if started.is_empty() {
            return;
        }
        let runs = |id: &str| self.tracks.iter().any(|track| track.runs() && track.key.0 == place && track.key.1 == id);
        state.running.retain(|job| job.kind.is_small() != small || runs(&job.id));
        let mut real = state.clone();
        let mut chosen: Vec<Ticket> = Vec::new();
        for _ in &started {
            let decision = decide(&state);
            let start = if small { decision.small } else { decision.start };
            // Something did start, so there was room: the first of its line, when the rules see none.
            let start = start.or_else(|| {
                let kinds =
                    |id: &&String| state.waiting.iter().any(|job| job.id == **id && job.kind.is_small() == small);
                let id = decision.order.iter().find(kinds)?.clone();
                Some(Start { id, on_trial: false })
            });
            let Some(start) = start else { break };
            chosen.extend(state.waiting.iter().find(|job| job.id == start.id).cloned());
            state.start(&start);
        }
        for id in &started {
            real.start(&Start { id: id.to_string(), on_trial: false });
        }
        self.owes.insert(place.into(), real.owes);
        for id in &started {
            let same = chosen.iter().any(|job| job.id == **id);
            let other = chosen.iter().find(|job| started.iter().all(|id| **id != job.id));
            let judged = match other {
                Some(job) if !same => Judged::Instead(job.project.clone(), job.tree.clone()),
                _ => Judged::Same,
            };
            if let Some(track) = self.tracks.iter_mut().find(|track| track.key.0 == place && track.key.1 == **id) {
                track.rules = Some(judged);
            }
        }
    }

    fn count_checks(&mut self, place: &str, started: &[String]) {
        let is_new = |track: &&Track| track.key.0 == place && started.contains(&track.key.1);
        for kind in self.tracks.iter().filter(is_new).map(|track| track.job.kind) {
            match kind {
                Kind::Check => self.checks_in_a_row += 1,
                Kind::Build | Kind::Booking => self.checks_in_a_row = 0,
                Kind::Small => {}
            }
        }
    }

    fn end_row(&mut self, now: Seconds) {
        if self.tracks.iter().any(|track| track.runs() && track.job.kind == Kind::Check) {
            self.last_check = now;
        } else if now - self.last_check > ROW {
            self.checks_in_a_row = 0;
        }
    }

    /// Moves what is over for good into the history.
    fn settle(&mut self, now: Seconds) -> Vec<Line> {
        let settled =
            |track: &mut Track| track.over.is_some_and(|over| over.told || !(0..SETTLED).contains(&(now - over.at)));
        let over: Vec<Track> = self.tracks.extract_if(.., settled).collect();
        self.told.extend(over.iter().map(|track| track.key.clone()));
        let over: Vec<Record> = over.iter().map(|track| track.record(now)).collect();
        // Enough for the usual length of checks; the sum of the day and of the last hour need less.
        let from = self.zone.midnight(now) - DAYS_BACK * 24 * 3600;
        self.records.retain(|record| record.ended >= from);
        self.records.extend(over.iter().cloned());
        self.keep_the_latest();
        over.into_iter().map(Line::Job).collect()
    }

    fn keep_the_latest(&mut self) {
        self.records.drain(..self.records.len().saturating_sub(RECORDS));
    }

    /// Asks the rules about the line of one source, and writes to its jobs why they wait as far as that is known. The shared queue
    /// has rules of its own: what ours say about its jobs goes only into the history.
    fn explain(&mut self, connector: &Connector, facts: &mut Facts, now: Seconds, step: Seconds, around: Around) {
        let place = connector.kind.place();
        if matches!(connector.kind, SourceKind::Status { .. }) {
            return; // whoever writes these files has rules of its own
        }
        let small = matches!(connector.kind, SourceKind::Greeting(_));
        for job in facts.running.iter_mut().chain(&mut facts.waiting) {
            if matches!(job.kind, Kind::Check | Kind::Build) {
                job.expected = job.expected.or_else(|| self.usual(job)?.try_into().ok());
            }
        }
        let room = facts.room.unwrap_or_default();
        let state = self.state(&place, small, room, now, around);
        let decision = decide(&state);
        let sure = !small
            || room.processors.is_some() && facts.running.iter().chain(&facts.waiting).all(|job| job.mb.is_some());
        // From what the machine itself says about its jobs. When a waiting check gets its turn, nobody knows.
        let starts = if small && sure && !facts.waiting.is_empty() {
            let waiting = state.waiting.iter().filter(|job| job.kind.is_small()).cloned().collect();
            rules::forecast(&State { waiting, ..state.clone() })
        } else {
            BTreeMap::new()
        };
        self.note_starts(&place, small, sure, &state, now);
        if small {
            let is_small = |id: &&String| state.waiting.iter().any(|job| job.id == **id && job.kind.is_small());
            let head = decision.order.iter().find(is_small).filter(|_| decision.small.is_none());
            for track in self.tracks.iter_mut().filter(|track| track.key.0 == place) {
                track.stuck = (head == Some(&track.key.1)).then(|| track.stuck.unwrap_or(now));
            }
        }
        let short = around.memory.map(|memory| self.limits.without_owner(memory.free_mb));
        let runs = |kind| facts.running.iter().any(|job| job.kind == kind);
        let taken = [(Kind::Booking, Why::Booking), (Kind::Build, Why::Check), (Kind::Check, Why::Check)];
        let taken = taken.into_iter().find(|(kind, _)| runs(*kind)).map(|(_, why)| why);
        for (number, job) in facts.waiting.iter_mut().enumerate() {
            let by_rules = decision.why.get(&job.id).copied();
            let head = if small {
                // The rules guess where the machine knows.
                room.why.or(by_rules.filter(|why| sure || *why == Why::Booking))
            } else {
                taken.or(short.zip(job.mb).filter(|(free, mb)| mb > free).map(|_| Why::Memory))
            };
            job.why = match number {
                _ if around.paused => Some(Why::Paused),
                0 => head,
                _ => by_rules.filter(|_| small && sure).or(Some(Why::Turn)),
            };
            job.starts_in = starts.get(&job.id).copied().filter(|later| *later > 0);
            let waits = state.waiting.iter().find(|ticket| ticket.id == job.id).cloned();
            if let Some(track) = self.tracks.iter_mut().find(|track| track.key.0 == place && track.key.1 == job.id) {
                let waited = step.min(now - track.came.unwrap_or(now)).max(0);
                if let Some(why) = job.why {
                    *track.waited_for.entry(why).or_default() += waited;
                }
                // For people: the owner's own pause is nobody's long wait, whatever the rules make of it.
                let pause_s = job.paused.max(track.waited_for.get(&Why::Paused).copied().unwrap_or(0));
                job.late = waits.is_some_and(|ticket| self.limits.has_waited_long(&Ticket { pause_s, ..ticket }));
            }
        }
        self.before.insert(place, Before { state, small });
    }

    /// When the rules would have started a job for the first time. Only where all they need is known.
    fn note_starts(&mut self, place: &str, small: bool, sure: bool, state: &State, now: Seconds) {
        let mut state = state.clone();
        if !sure {
            return;
        }
        loop {
            let decision = decide(&state);
            let Some(start) = (if small { decision.small } else { decision.start }) else { break };
            if let Some(track) = self.tracks.iter_mut().find(|track| track.key.0 == place && track.key.1 == start.id) {
                track.rules_start.get_or_insert(now);
            }
            state.start(&start);
        }
    }

    /// What the rules get to see: the line of this source, and those of the other kind that run or wait beside it.
    fn state(&self, place: &str, small: bool, room: Room, now: Seconds, around: Around) -> State {
        let counts = |track: &&Track| {
            let other_small_line = small && track.job.kind.is_small() && track.key.0 != place;
            track.is_open() && track.ruled && !other_small_line
        };
        let ticket = |track: &Track| {
            let usual = if track.job.kind.is_small() { None } else { self.usual(&track.job) };
            let ticket = track.ticket(now, &self.limits, usual);
            // Numbers are only unique inside one source.
            if track.key.0 == place {
                ticket
            } else {
                Ticket { id: format!("{}#{}", track.key.0, track.key.1), ..ticket }
            }
        };
        let tickets =
            |runs: bool| self.tracks.iter().filter(counts).filter(|track| track.runs() == runs).map(ticket).collect();
        let hour = now - self.limits.last_s;
        let settling = self.over(now);
        let used = self.records.iter().chain(&settling).filter(|record| record.ended > hour).map(|record| Used {
            project: record.project.clone(),
            tree: record.tree.clone(),
            cpu_s: record.used_since(hour),
        });
        let bookings = || self.records.iter().filter(|record| record.kind == Kind::Booking && record.started.is_some());
        let midnight = self.zone.midnight(now);
        let standard = Pc::default();
        State {
            limits: self.limits.clone(),
            pc: Pc {
                places: room.places.unwrap_or(standard.places),
                processors: room.processors,
                memory_mb: room.memory_mb,
                // Not judged: today the small jobs' machine gives memory back for a check, and nobody says how much.
                free_mb: None,
                paused: around.paused,
                ..standard
            },
            running: tickets(true),
            waiting: tickets(false),
            used: used.collect(),
            owes: self.owes.get(place).copied().unwrap_or_default(),
            checks_in_a_row: self.checks_in_a_row,
            booking_ended_s: bookings().map(|record| now - record.ended).min(),
            bookings_today_s: bookings().filter(|record| record.ended >= midnight).map(Record::ran).sum(),
            by_day: self.zone.is_day(now),
        }
    }

    /// The middle of what the last ones of this project took.
    fn usual(&self, job: &Job) -> Option<Seconds> {
        let same = |record: &&Record| {
            record.kind == job.kind
                && record.project == job.project
                && record.lost.is_none()
                && record.end != End::Stopped
        };
        let last = self.records.iter().rev().filter(same).map(Record::ran).filter(|ran| *ran > 0).take(USUAL_OF);
        let mut last: Vec<Seconds> = last.collect();
        last.sort_unstable();
        last.get(last.len() / 2).copied()
    }

    fn moment(&self, now: Seconds, around: Around) -> Moment {
        let count =
            |small: bool| self.tracks.iter().filter(|track| track.runs() && track.job.kind.is_small() == small).count();
        Moment {
            at: now,
            free_mb: around.memory.map(|memory| memory.free_mb),
            busy: around.busy,
            small: count(true),
            large: count(false),
            waiting: self.tracks.iter().filter(|track| track.waits()).count(),
        }
    }

    /// Those that are over but not in the history yet.
    fn over(&self, now: Seconds) -> Vec<Record> {
        self.tracks.iter().filter(|track| !track.is_open()).map(|track| track.record(now)).collect()
    }

    fn day(&self, now: Seconds) -> Day {
        let midnight = self.zone.midnight(now);
        let open: Vec<Record> =
            self.tracks.iter().filter(|track| track.is_open()).map(|track| track.record(now)).collect();
        // A quarter of an hour without anybody watching is nothing to tell about.
        let since = self.first_moment.filter(|first| first - midnight > 15 * 60);
        Day { since, ..day(self.records.iter().chain(&self.over(now)), &open, midnight) }
    }
}
