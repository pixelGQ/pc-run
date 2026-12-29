//! Who starts next, why each of the others waits, and about when it starts.
//!
//! One PC, two lines. Small jobs share a machine: they need a place, processors and memory in it. The others, a full check, a
//! build or a booking, have a machine of their own, and only one of them runs at a time. `cases/queue-cases.json` holds the
//! answers that any program with these rules has to give; `tests/cases.rs` asks this one.
//!
//! Everything here is a pure function of a `State`: the same question gets the same answer, and nothing is started.

use crate::Seconds;
use crate::ticket::{Kind, Ticket, Way, Why};
use serde::Deserialize;
use std::cmp::Ordering;
use std::collections::BTreeMap;

/// The numbers of the rules. They are first values, so none of them stands anywhere else.
#[derive(Clone, Debug, PartialEq, Deserialize)]
#[serde(default, deny_unknown_fields)]
pub struct Limits {
    /// After this time a small job counts as late: every second start is for the oldest of them.
    pub late_small_s: Seconds,
    /// The same for a job with a machine of its own; then room is kept for it.
    pub late_check_s: Seconds,
    /// Projects and chats share by what they used in this time.
    pub last_s: Seconds,
    /// So many long jobs of one chat run at a time while others wait, and so many quick ones; so many of them may be for a merge.
    pub places_of_a_tree: usize,
    /// So many new commands may hold a quick place at a time, also those that turned out to be long.
    pub trials: usize,
    /// A command that took less than this last time is quick.
    pub quick_s: Seconds,
    /// A late one that finds no room for so long is only passed by quick ones: what ends then is for it.
    pub room_is_kept_after_s: Seconds,
    /// What a command that was never seen counts for.
    pub processors_of_a_new_command: f64,
    pub mb_of_a_new_command: u64,
    /// So often an urgent job may pass one for which room is kept.
    pub passes: u32,
    /// After so many full checks in a row the small jobs that have waited too long go first.
    pub checks_in_a_row: u32,
    /// The longest booking, and how much of a day bookings may take.
    pub booking_s: Seconds,
    pub bookings_of_a_day_s: Seconds,
    /// Small jobs keep so many processors beside a full check.
    pub least_processors: f64,
    /// This much memory is always the owner's.
    pub owner_mb: u64,
    /// So often a job that the program cut begins again by itself.
    pub cuts: u32,
}

impl Default for Limits {
    fn default() -> Self {
        Self {
            late_small_s: 600,
            late_check_s: 900,
            last_s: 3600,
            places_of_a_tree: 2,
            trials: 2,
            quick_s: 60,
            room_is_kept_after_s: 120,
            processors_of_a_new_command: 1.0,
            mb_of_a_new_command: 700,
            passes: 1,
            checks_in_a_row: 2,
            booking_s: 12 * 60,
            bookings_of_a_day_s: 60 * 60,
            least_processors: 3.0,
            owner_mb: 4096,
            cuts: 3,
        }
    }
}

/// What the PC has. A number that nobody knows is None and limits nothing.
#[derive(Clone, Debug, PartialEq, Deserialize)]
#[serde(default, deny_unknown_fields)]
pub struct Pc {
    /// For small jobs together.
    pub places: usize,
    /// Of these, those that long jobs do not get.
    pub quick_places: usize,
    /// For all small jobs together now; beside a full check what that one leaves, see `Limits::beside`.
    pub processors: Option<f64>,
    pub memory_mb: Option<u64>,
    /// For a machine of its own, without the owner's part.
    pub free_mb: Option<u64>,
    /// The owner has the PC: nothing new starts.
    pub paused: bool,
}

impl Default for Pc {
    fn default() -> Self {
        Self { places: 8, quick_places: 2, processors: None, memory_mb: None, free_mb: None, paused: false }
    }
}

/// What the ended jobs of a chat took of the processors in the last hour, in seconds of one.
#[derive(Clone, Debug, PartialEq, Deserialize)]
pub struct Used {
    pub project: String,
    #[serde(default)]
    pub tree: String,
    pub cpu_s: f64,
}

/// A start before the oldest late job is a debt to it.
#[derive(Clone, Copy, Debug, Default, PartialEq, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Owes {
    #[default]
    Nothing,
    /// It goes before the next ordinary one, or the next one for a merge.
    Any,
    /// It goes before the next urgent one too.
    Urgent,
}

#[derive(Clone, Debug, Default, PartialEq)]
pub struct State {
    pub limits: Limits,
    pub pc: Pc,
    pub running: Vec<Ticket>,
    pub waiting: Vec<Ticket>,
    pub used: Vec<Used>,
    pub owes: Owes,
    /// Full checks that ran one after the other until now.
    pub checks_in_a_row: u32,
    /// Since the end of the last booking.
    pub booking_ended_s: Option<Seconds>,
    pub bookings_today_s: Seconds,
    pub by_day: bool,
}

#[derive(Clone, Debug, Default, PartialEq)]
pub struct Decision {
    /// Who starts now. Whoever starts it asks again afterwards: there may be room for one more.
    pub start: Option<Start>,
    /// The small one that starts now, also when another one with a machine of its own starts first.
    pub small: Option<Start>,
    /// Those that get a machine of their own, then the small ones, each line as it would start.
    pub order: Vec<String>,
    /// For all who wait and do not start now.
    pub why: BTreeMap<String, Why>,
}

#[derive(Clone, Debug, PartialEq)]
pub struct Start {
    pub id: String,
    pub on_trial: bool,
}

/// What becomes of a job that the program cut, not its own fault.
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum AfterCut {
    /// It begins again and keeps its age.
    Again,
    /// It ends as "no result", never as red.
    NoResult,
}

impl Limits {
    pub fn after_cut(&self, times: u32) -> AfterCut {
        if times < self.cuts { AfterCut::Again } else { AfterCut::NoResult }
    }

    pub fn may_book(&self, seconds: Seconds) -> bool {
        (1..=self.booking_s).contains(&seconds)
    }

    /// The processors for small jobs beside a job with a machine of its own.
    pub fn beside(&self, all: f64, other: f64) -> f64 {
        (all - other).max(self.least_processors).min(all)
    }

    /// The memory for machines when so much is free.
    pub fn without_owner(&self, free_mb: u64) -> u64 {
        free_mb.saturating_sub(self.owner_mb)
    }

    fn is_known_quick(&self, job: &Ticket) -> bool {
        job.usual_s.is_some_and(|usual| usual < self.quick_s)
    }

    /// A promise for a minute: one that runs longer loses the quick place, not the run.
    fn runs_quick(&self, job: &Ticket) -> bool {
        (self.is_known_quick(job) || job.on_trial) && job.for_s < self.quick_s
    }

    /// Longer than its limit, without the time in a pause.
    pub fn has_waited_long(&self, job: &Ticket) -> bool {
        self.beyond_limit(job) > 0
    }

    /// For how long it has waited long.
    fn beyond_limit(&self, job: &Ticket) -> Seconds {
        let limit = if job.kind.is_small() { self.late_small_s } else { self.late_check_s };
        job.waits_s - job.pause_s - limit
    }

    /// Whether every second start is for it, once it is the oldest.
    pub fn is_late(&self, job: &Ticket) -> bool {
        // Who waited through a pause has waited long enough, among the small ones.
        job.kind.is_small() && job.pause_s > 0 || self.has_waited_long(job)
    }
}

/// The small jobs stand still for one with a machine of its own.
#[derive(Clone, Copy)]
struct Kept {
    why: Why,
    /// It only waits yet, and an urgent job may go past it.
    passable: bool,
}

pub fn decide(state: &State) -> Decision {
    let (large, small) = (state.large(), state.small_line());
    let mut decision =
        Decision { order: large.iter().chain(&small).map(|job| job.id.clone()).collect(), ..Decision::default() };
    if state.pc.paused {
        decision.why = decision.order.iter().map(|id| (id.clone(), Why::Paused)).collect();
        return decision;
    }
    let (start, kept) = state.pick_large(&large, &mut decision.why);
    let start = start.map(|job| Start { id: job.id.clone(), on_trial: false });
    decision.small = state.pick_small(&small, kept, &mut decision.why);
    decision.start = start.or_else(|| decision.small.clone());
    if let Some(start) = &decision.start {
        decision.why.remove(&start.id);
    }
    // One that could start too, but one at a time.
    for id in &decision.order {
        if decision.start.as_ref().is_some_and(|start| start.id != *id) {
            decision.why.entry(id.clone()).or_insert(Why::Turn);
        }
    }
    decision
}

/// About how many seconds from now each waiting job starts, by what the same commands took before. Nothing is said about a job
/// that has to wait for the end of one whose length nobody knows.
pub fn forecast(state: &State) -> BTreeMap<String, Seconds> {
    /// Enough for what a person looks at, and an end for the search.
    const STEPS: usize = 60;
    let (mut state, mut later, mut starts) = (state.clone(), 0, BTreeMap::new());
    for _ in 0..STEPS {
        let decision = decide(&state);
        if let Some(start) = decision.start {
            starts.insert(start.id.clone(), later);
            state.start(&start);
            continue;
        }
        let head = state.small_line().first().map(|job| job.id.clone());
        let left = |job: &Ticket| job.usual_s.map(|usual| usual - job.for_s).filter(|left| *left > 0);
        let Some(step) = state.running.iter().filter_map(left).min() else { break };
        state.running.retain(|job| left(job) != Some(step));
        state.running.iter_mut().for_each(|job| job.for_s += step);
        state.waiting.iter_mut().for_each(|job| job.waits_s += step);
        if let Some(head) = state.waiting.iter_mut().find(|job| Some(&job.id) == head.as_ref()) {
            head.no_room_s += step;
        }
        later += step;
    }
    starts
}

impl State {
    /// Moves a job from those that wait to those that run, and keeps account of it.
    pub fn start(&mut self, start: &Start) {
        let Some(place) = self.waiting.iter().position(|job| job.id == start.id) else { return };
        let small: Vec<&Ticket> = self.waiting.iter().filter(|job| job.kind.is_small()).collect();
        let job = &self.waiting[place];
        match job.kind {
            Kind::Small => {
                self.owes = owed(self.owes, job, self.oldest_late(&self.free(&small, &self.places())));
                // Two in a row let the small ones that are late go first; once those have started, checks count anew.
                if self.limits.is_late(job) && small.iter().filter(|job| self.limits.is_late(job)).count() == 1 {
                    self.checks_in_a_row = 0;
                }
            }
            Kind::Check => self.checks_in_a_row += 1,
            Kind::Build | Kind::Booking => self.checks_in_a_row = 0,
        }
        let mut job = self.waiting.remove(place);
        (job.for_s, job.on_trial) = (0, start.on_trial);
        self.running.push(job);
    }

    /// One urgent job for each project and two for a merge for each chat; one more of a kind goes the ordinary way.
    pub fn way_for(&self, project: &str, tree: &str, way: Way) -> Way {
        let own = |job: &&Ticket| job.way == way && job.project == project && (way == Way::Urgent || job.tree == tree);
        let most = if way == Way::Urgent { 1 } else { self.limits.places_of_a_tree };
        if self.running.iter().chain(&self.waiting).filter(own).count() < most { way } else { Way::Ordinary }
    }

    // --- jobs with a machine of their own ---

    /// Urgent ones, late ones, those for a merge, then the project that used least of the PC in the last hour.
    fn large(&self) -> Vec<&Ticket> {
        let shares = Shares::new(self);
        let class = |job: &Ticket| match job.way {
            Way::Urgent => 0,
            _ if self.limits.is_late(job) => 1,
            Way::First => 2,
            Way::Ordinary => 3,
        };
        let share = |job: &Ticket| if class(job) == 3 { shares.project(job) } else { 0.0 };
        let mut jobs: Vec<&Ticket> = self.waiting.iter().filter(|job| !job.kind.is_small()).collect();
        jobs.sort_by(|a, b| {
            class(a).cmp(&class(b)).then(share(a).total_cmp(&share(b))).then(b.waits_s.cmp(&a.waits_s))
        });
        jobs
    }

    /// Who of them starts, and for whom the small jobs have to stand still.
    fn pick_large<'a>(
        &self,
        line: &[&'a Ticket],
        why: &mut BTreeMap<String, Why>,
    ) -> (Option<&'a Ticket>, Option<Kept>) {
        let mut say = |job: &Ticket, word| _ = why.insert(job.id.clone(), word);
        if let Some(other) = self.running.iter().find(|job| !job.kind.is_small()) {
            let booked = other.kind == Kind::Booking;
            let word = if booked { Why::Booking } else { Why::Check };
            line.iter().for_each(|job| say(job, word));
            return (None, booked.then_some(Kept { why: word, passable: false }));
        }
        let (later, line): (Vec<&Ticket>, Vec<&Ticket>) = line.iter().copied().partition(|job| self.is_too_much(job));
        later.iter().for_each(|job| say(job, Why::Later));
        let Some((&head, others)) = line.split_first() else { return (None, None) };
        others.iter().for_each(|job| say(job, Why::Turn));
        let booking = head.kind == Kind::Booking;
        let Some(word) = self.stops_large(head) else {
            return (Some(head), booking.then_some(Kept { why: Why::Booking, passable: false }));
        };
        say(head, word);
        // Room is kept for a late one, unless it lets others go first.
        let keeps = self.limits.is_late(head) && word != Why::Turn;
        let kept = if booking { Why::Booking } else { Why::Kept };
        (None, keeps.then_some(Kept { why: kept, passable: head.passed < self.limits.passes }))
    }

    /// Bookings take an hour of a day at most.
    fn is_too_much(&self, job: &Ticket) -> bool {
        let long = job.usual_s.unwrap_or(self.limits.booking_s);
        job.kind == Kind::Booking && self.by_day && self.bookings_today_s + long > self.limits.bookings_of_a_day_s
    }

    fn stops_large(&self, job: &Ticket) -> Option<Why> {
        let small = |job: &&Ticket| job.kind.is_small();
        match job.kind {
            Kind::Booking => {
                // What the last booking held back has started before the next one comes.
                let held = |other: &Ticket| self.booking_ended_s.is_some_and(|ended| other.waits_s > ended);
                if self.waiting.iter().any(|other| other.id != job.id && other.kind != Kind::Booking && held(other)) {
                    return Some(Why::Turn);
                }
                if !self.running.is_empty() {
                    return Some(Why::Place);
                }
            }
            Kind::Check => {
                let late = self.waiting.iter().filter(small).any(|job| self.limits.is_late(job));
                if self.checks_in_a_row >= self.limits.checks_in_a_row && late && job.way != Way::Urgent {
                    return Some(Why::Turn);
                }
            }
            Kind::Build | Kind::Small => {}
        }
        self.pc.free_mb.is_some_and(|free| job.mb > free).then_some(Why::Memory)
    }

    // --- small jobs ---

    fn small(&self) -> impl Iterator<Item = &Ticket> {
        self.running.iter().filter(|job| job.kind.is_small())
    }

    fn long(&self) -> impl Iterator<Item = &Ticket> {
        self.small().filter(|job| !self.limits.runs_quick(job))
    }

    fn quick(&self) -> usize {
        self.small().filter(|job| self.limits.runs_quick(job)).count()
    }

    /// Whose place it takes, and whether only a quick one. A new command takes a long one, also on trial: half of them turn out to
    /// be long.
    fn place<'a>(&self, job: &'a Ticket) -> Place<'a> {
        (&job.project, &job.tree, self.limits.is_known_quick(job) && job.for_s < self.limits.quick_s)
    }

    fn places(&self) -> BTreeMap<Place<'_>, usize> {
        let mut places = BTreeMap::new();
        for job in self.small() {
            *places.entry(self.place(job)).or_default() += 1;
        }
        places
    }

    /// Those of the waiting jobs that the limits of their chat let start: so many places of a kind, and twice as many in all, for
    /// a quick one that runs on counts as a long one. Everybody when only one chat waits, or when each of them has its places.
    fn free<'a>(&self, waiting: &[&'a Ticket], places: &BTreeMap<Place<'_>, usize>) -> Vec<&'a Ticket> {
        let (most, of) = (self.limits.places_of_a_tree, |place: Place<'_>| places.get(&place).copied().unwrap_or(0));
        let has_its_places = |job: &Ticket| {
            let (project, tree, quick) = self.place(job);
            let (same, other) = (of((project, tree, quick)), of((project, tree, !quick)));
            same >= most || same + other >= 2 * most
        };
        let alone = waiting.windows(2).all(|two| two[0].tree == two[1].tree && two[0].project == two[1].project);
        let free = |job: &&'a Ticket| alone || !job.way.is_ordinary() || !has_its_places(job);
        let free: Vec<&Ticket> = waiting.iter().copied().filter(free).collect();
        if free.is_empty() { waiting.to_vec() } else { free }
    }

    fn processors_allow(&self, wanted: f64) -> bool {
        // A hair more, so that 0.1 + 0.2 fits into 0.3.
        self.pc.processors.is_none_or(|all| wanted <= all + 1e-6)
    }

    fn long_use(&self) -> f64 {
        self.long().map(|job| job.processors).sum()
    }

    /// Whether there is a place and enough of the processors. Quick jobs do not count for a long one, or a stream of them
    /// would keep it waiting for ever; one quick job may always run beside the long ones.
    fn fits(&self, job: &Ticket) -> bool {
        let (used, quick, long) = (self.long_use(), self.quick(), self.long().count());
        if job.way == Way::Urgent && self.processors_allow(used + 1.0) {
            return true;
        }
        if self.limits.is_known_quick(job) {
            return quick == 0 || self.processors_allow(used + quick as f64 + 1.0);
        }
        let places = self.pc.places.saturating_sub(self.pc.quick_places);
        long == 0 || long < places && self.processors_allow(used + job.processors)
    }

    fn has_room(&self, job: &Ticket) -> bool {
        let taken: u64 = self.small().map(|run| run.mb).sum();
        self.pc.memory_mb.is_none_or(|all| job.mb.saturating_add(taken) <= all)
    }

    /// A command that was never seen may try a quick place, when a processor is free for it.
    fn may_try(&self, job: &Ticket) -> bool {
        job.usual_s.is_none()
            && self.small().filter(|run| run.on_trial).count() < self.limits.trials
            && self.processors_allow(self.long_use() + self.quick() as f64 + 1.0)
    }

    fn pick_small(&self, line: &[&Ticket], kept: Option<Kept>, why: &mut BTreeMap<String, Why>) -> Option<Start> {
        let first = *line.first()?;
        let start = |job: &Ticket| Some(Start { id: job.id.clone(), on_trial: false });
        let can = |job: &&&Ticket| self.fits(job) && self.has_room(job);
        let free = self.free(line, &self.places());
        let is_capped = |job: &Ticket| free.iter().all(|other| other.id != job.id);
        if let Some(Kept { why: word, passable }) = kept {
            line.iter().for_each(|job| _ = why.insert(job.id.clone(), word));
            // Quick ones slip through where only memory is missing, one at a time.
            let slips = word == Why::Kept && self.quick() == 0;
            let may = |job: &&&Ticket| {
                passable && job.way == Way::Urgent || slips && self.limits.is_known_quick(job) && !is_capped(job)
            };
            return line.iter().filter(may).find(can).and_then(|job| start(job));
        }
        for job in line {
            why.insert(job.id.clone(), if is_capped(job) { Why::Tree } else { Why::Turn });
        }
        if self.small().next().is_none() {
            return start(first); // nobody else would make room for it
        }
        if self.small().count() >= self.pc.places {
            why.insert(first.id.clone(), Why::Place);
            return None;
        }
        let line: Vec<&Ticket> = line.iter().copied().filter(|job| !is_capped(job)).collect();
        let first = *line.first()?;
        let (fits, room) = (self.fits(first), self.has_room(first));
        if fits && room {
            return start(first);
        }
        why.insert(first.id.clone(), if fits { Why::Memory } else { self.lacks(first) });
        if self.limits.is_late(first) && first.passed < self.limits.passes {
            let urgent = line.iter().filter(|job| job.way == Way::Urgent && job.id != first.id).find(can);
            if let Some(job) = urgent {
                return start(job);
            }
        }
        let long = self.limits.has_waited_long(first);
        // One that waits for memory only lets one quick one pass at a time, or it would never get it. When it has waited long, the
        // next one passes only after the end of the last, also of one that took longer than promised: a row of these would hold the
        // memory for good. One from before that moment keeps nobody waiting, it is through some time.
        let since = self.limits.beyond_limit(first);
        let in_a_row = |run: &Ticket| (self.limits.is_known_quick(run) || run.on_trial) && run.for_s < since;
        if !room && (fits && self.quick() > 0 || self.small().any(in_a_row)) {
            return None;
        }
        if let Some(job) = line.iter().filter(|job| self.limits.is_known_quick(job)).find(can) {
            return start(job);
        }
        // What an urgent one or one for a merge waits for goes to nobody else.
        if !first.way.is_ordinary() {
            let tries = self.may_try(first) && self.has_room(first);
            return tries.then(|| Start { id: first.id.clone(), on_trial: true });
        }
        // What one that has waited long lacks is not given away for long: memory not at all, processors and places only for a
        // while. A pause does not count here: after it everybody is late, and each large one would keep its room at once.
        if long && (!room || first.no_room_s >= self.limits.room_is_kept_after_s) {
            line.iter().skip(1).for_each(|job| _ = why.insert(job.id.clone(), Why::Kept));
            return None;
        }
        // A second place for its own chat would only keep it waiting.
        let own = |job: &Ticket| long && job.project == first.project && job.tree == first.tree;
        if let Some(job) = line.iter().find(|job| !own(job) && self.may_try(job) && self.has_room(job)) {
            return Some(Start { id: job.id.clone(), on_trial: true });
        }
        if long { None } else { line.iter().find(can).and_then(|job| start(job)) }
    }

    /// What one that does not fit is short of.
    fn lacks(&self, job: &Ticket) -> Why {
        let small = job.way == Way::Urgent || self.limits.is_known_quick(job);
        let places = self.pc.places.saturating_sub(self.pc.quick_places);
        if !small && self.long().count() >= places { Why::Place } else { Why::Processors }
    }

    fn oldest_late<'a>(&self, jobs: &[&'a Ticket]) -> Option<&'a Ticket> {
        let late = jobs.iter().copied().filter(|job| self.limits.is_late(job) && job.way != Way::Urgent);
        late.reduce(|oldest, job| if job.waits_s > oldest.waits_s { job } else { oldest })
    }

    /// The small jobs as they would start, as far as that is known now. An urgent one, one for a merge, then the job whose
    /// project used least lately, of those the one whose chat used least, then the oldest. Every second start is for the
    /// oldest late one.
    fn small_line(&self) -> Vec<&Ticket> {
        let (mut shares, mut places) = (Shares::new(self), self.places());
        let mut left: Vec<&Ticket> = self.waiting.iter().filter(|job| job.kind.is_small()).collect();
        let (mut line, mut owes) = (Vec::with_capacity(left.len()), self.owes);
        while !left.is_empty() {
            let may = self.free(&left, &places);
            let Some(mut job) =
                may.iter().copied().reduce(|best, job| if shares.compare(job, best).is_lt() { job } else { best })
            else {
                break;
            };
            let oldest = self.oldest_late(&may);
            if let Some(oldest) = oldest
                && (owes == Owes::Urgent || owes == Owes::Any && job.way != Way::Urgent)
            {
                job = oldest;
            }
            owes = owed(owes, job, oldest);
            left.retain(|other| other.id != job.id);
            shares.add(job);
            *places.entry(self.place(job)).or_default() += 1;
            line.push(job);
        }
        line
    }
}

/// What the queue owes to the oldest late job after this start: nothing when it was that one, else the next start, and before
/// an urgent one only when this one was urgent too.
fn owed(owes: Owes, job: &Ticket, oldest: Option<&Ticket>) -> Owes {
    if oldest.is_some_and(|oldest| oldest.id == job.id) {
        Owes::Nothing
    } else if job.way == Way::Urgent || owes == Owes::Urgent {
        Owes::Urgent
    } else {
        Owes::Any
    }
}

/// What a running job has used until now. It holds a place too, so one processor is the least.
fn taken(job: &Ticket, seconds: Seconds) -> f64 {
    job.processors.max(1.0) * seconds as f64
}

/// Of a project, its chat, and whether a quick one.
type Place<'a> = (&'a str, &'a str, bool);

/// What projects and chats used lately, with the jobs of a line added one after the other.
struct Shares<'a> {
    projects: BTreeMap<&'a str, f64>,
    trees: BTreeMap<(&'a str, &'a str), f64>,
}

impl<'a> Shares<'a> {
    fn new(state: &'a State) -> Self {
        let mut shares = Self { projects: BTreeMap::new(), trees: BTreeMap::new() };
        for used in &state.used {
            shares.give(&used.project, &used.tree, used.cpu_s);
        }
        for job in &state.running {
            shares.give(&job.project, &job.tree, taken(job, job.for_s));
        }
        shares
    }

    fn give(&mut self, project: &'a str, tree: &'a str, amount: f64) {
        *self.projects.entry(project).or_default() += amount;
        *self.trees.entry((project, tree)).or_default() += amount;
    }

    fn add(&mut self, job: &'a Ticket) {
        self.give(&job.project, &job.tree, taken(job, job.usual_s.unwrap_or(60)));
    }

    fn project(&self, job: &Ticket) -> f64 {
        self.projects.get(&*job.project).copied().unwrap_or_default()
    }

    /// Less: the first one goes before the second one.
    fn compare(&self, a: &Ticket, b: &Ticket) -> Ordering {
        let class = |job: &Ticket| match job.way {
            Way::Urgent => 0,
            Way::First => 1,
            Way::Ordinary => 2,
        };
        let tree = |job: &Ticket| self.trees.get(&(&*job.project, &*job.tree)).copied().unwrap_or_default();
        let share = if class(a) == 2 && class(b) == 2 {
            self.project(a).total_cmp(&self.project(b)).then(tree(a).total_cmp(&tree(b)))
        } else {
            Ordering::Equal
        };
        class(a).cmp(&class(b)).then(share).then(b.waits_s.cmp(&a.waits_s))
    }
}
