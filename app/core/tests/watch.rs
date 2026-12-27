//! Made-up lines, look by look: what gets into the history, and what the rules say beside it.

use queue_core::Seconds;
use queue_core::clock::Zone;
use queue_core::settings::{Connector, Kind, Machine};
use queue_core::source::work::Work;
use queue_core::source::{Answer, Ended, Facts, Job, Memory, Outcome, Room};
use queue_core::watch::{Around, Watch};
use queue_engine::history::{Day, End, Judged, Line, Lost, Moment, Record};
use queue_engine::journal::Journal;
use queue_engine::ticket::{Kind as JobKind, Way, Why};
use std::path::PathBuf;

mod common;
use common::Folder;

/// 2026-12-23T12:00:00Z
const NOW: Seconds = 1_798_027_200;
const DAY: &str = "2026-12-23";

fn queue() -> Connector {
    Connector { name: "Queue".into(), kind: Kind::Queue { folder: "/tests/queue".into() } }
}

fn machine() -> Connector {
    Connector { name: "Machine".into(), kind: Kind::Greeting(Machine { port: 45000, ..Machine::default() }) }
}

fn small(id: &str, project: &str, tree: &str, since: Seconds) -> Job {
    let work = Some(Work::of("npm test --token=hunter2"));
    let title = "npm test --token=hunter2".into();
    Job {
        id: id.into(),
        project: project.into(),
        detail: tree.into(),
        title,
        work,
        since: Some(since),
        ..Job::default()
    }
}

fn check(id: &str, project: &str, since: Seconds) -> Job {
    let (mb, processors) = (Some(12_288), Some(8.0));
    Job { kind: JobKind::Check, limit: Some(540), mb, processors, ..small(id, project, "pull-request-7", since) }
}

fn on(running: Vec<Job>, waiting: Vec<Job>) -> Facts {
    Facts { running, waiting, ..Facts::only(Answer::On) }
}

struct Try {
    folder: Folder,
    watch: Watch,
    sources: Vec<Connector>,
    around: Around,
}

impl Try {
    fn new(name: &str, sources: Vec<Connector>) -> Self {
        let folder = Folder::new(&format!("watch-{name}"));
        let watch = Self::watch(folder.0.join("history"), NOW);
        Self { folder, watch, sources, around: Around::default() }
    }

    fn watch(folder: PathBuf, now: Seconds) -> Watch {
        Watch::new(Journal::new(folder, 30, 100_000), now, Zone(0))
    }

    /// How long the first running job of the first source usually takes, as far as the watch knows it.
    fn usual(&mut self, at: Seconds, running: Job) -> Option<u32> {
        let mut sources = vec![(self.sources[0].clone(), on(vec![running], vec![]))];
        self.watch.see(NOW + at, Zone(0), &mut sources, self.around);
        sources[0].1.running[0].expected
    }

    /// One look so many seconds after noon. Gives back what the waiting jobs got to know.
    fn look(&mut self, at: Seconds, facts: Vec<Facts>) -> (Vec<Vec<Job>>, Day) {
        let mut sources: Vec<_> = self.sources.iter().cloned().zip(facts).collect();
        let day = self.watch.see(NOW + at, Zone(0), &mut sources, self.around);
        assert!(self.watch.works());
        (sources.into_iter().map(|(_, facts)| facts.waiting).collect(), day)
    }

    fn lines(&self) -> Vec<Line> {
        Journal::new(self.folder.0.join("history"), 30, 100_000).read(DAY)
    }

    fn records(&self) -> Vec<Record> {
        let job = |line| if let Line::Job(record) = line { Some(record) } else { None };
        self.lines().into_iter().filter_map(job).collect()
    }
}

#[test]
fn a_full_check_from_its_arrival_to_its_end() {
    let mut one = Try::new("check", vec![queue()]);
    let runs = || check("1", "shop", NOW - 60);
    let waits = || check("2", "blog", NOW + 5);
    one.look(0, vec![on(vec![runs()], vec![])]);
    let (waiting, _) = one.look(10, vec![on(vec![runs()], vec![waits()])]);
    assert_eq!((waiting[0][0].why, waiting[0][0].late), (Some(Why::Check), false));
    for at in (20..=100).step_by(10) {
        one.look(at, vec![on(vec![runs()], vec![waits()])]);
    }
    let started = Job { since: Some(NOW + 105), ..waits() };
    one.look(110, vec![on(vec![started.clone()], vec![])]);
    for at in (120..=400).step_by(10) {
        one.look(at, vec![on(vec![started.clone()], vec![])]);
    }
    let (_, day) = one.look(410, vec![on(vec![], vec![])]);
    assert_eq!((day.unknown, day.judged, day.same), (2, 1, 1));
    assert_eq!(one.records().len(), 1); // the second one has ended just now and could come back
    one.look(600, vec![on(vec![], vec![])]);
    let records = one.records();
    let [first, second] = &records[..] else { panic!("{records:?}") };
    assert_eq!((first.came, first.started, first.ended), (None, Some(NOW - 60), NOW + 110));
    let times = (second.came, second.started, second.ended, second.end);
    assert_eq!(times, (Some(NOW + 5), Some(NOW + 105), NOW + 410, End::Unknown));
    assert_eq!(second.waited_for, [(Why::Check, 95)].into());
    assert_eq!((second.rules.clone(), second.rules_start), (Some(Judged::Same), None));
    assert_eq!((second.kind, second.mb), (JobKind::Check, Some(12_288)));
}

#[test]
fn a_large_job_takes_what_the_last_ones_took() {
    let mut one = Try::new("usual", vec![queue()]);
    assert_eq!(one.usual(0, check("1", "shop", NOW - 300)), None);
    one.look(10, vec![on(vec![], vec![])]);
    one.look(200, vec![on(vec![], vec![])]); // now it is over for good
    assert_eq!(one.usual(210, check("2", "shop", NOW + 205)), Some(310));
    assert_eq!(one.usual(220, check("3", "blog", NOW + 215)), None);
    let known = Job { expected: Some(70), ..check("4", "shop", NOW + 225) };
    assert_eq!(one.usual(230, known), Some(70));
    let booking = Job { kind: JobKind::Booking, ..check("5", "shop", NOW + 235) };
    assert_eq!(one.usual(240, booking), None);
}

#[test]
fn why_there_is_no_result() {
    let mut one = Try::new("lost", vec![queue(), machine()]);
    let limit = |id: &str| check(id, "shop", NOW - 535);
    let late = |id: &str| check(id, "blog", NOW - 800);
    let run = |id: &str| small(id, "shop", id, NOW - 50);
    let running =
        vec![limit("time"), Job { dead: true, ..check("died", "shop", NOW - 9) }, check("cancelled", "shop", NOW - 9)];
    one.look(0, vec![on(running, vec![late("left")]), on(vec![run("a"), run("b")], vec![])]);
    let gone = Facts { stopped: vec!["cancelled".into()], ..on(vec![], vec![]) };
    let (_, day) = one.look(10, vec![gone, Facts::only(Answer::Off)]);
    assert_eq!(day.lost, [(Lost::Machine, 2), (Lost::Left, 1), (Lost::Died, 1), (Lost::Time, 1)]);
    assert_eq!(day.unknown, 0);
    one.look(200, vec![on(vec![], vec![]), Facts::only(Answer::Off)]);
    let left = one.records().into_iter().find(|record| record.lost == Some(Lost::Left)).unwrap();
    assert_eq!((left.started, left.waited(), left.end), (None, Some(810), End::NoResult));
}

#[test]
fn a_job_that_begins_again_is_one_job() {
    let mut one = Try::new("again", vec![machine()]);
    let waits = || small("1", "shop", "a", NOW - 30);
    one.look(0, vec![on(vec![], vec![waits()])]);
    one.look(10, vec![on(vec![Job { since: Some(NOW + 4), ..waits() }], vec![])]);
    one.look(20, vec![Facts::only(Answer::Off)]);
    one.look(60, vec![on(vec![], vec![waits()])]);
    one.look(70, vec![on(vec![Job { since: Some(NOW + 66), ..waits() }], vec![])]);
    let end = Ended { id: "1".into(), at: NOW + 80, result: Outcome::Passed, ..Ended::default() };
    one.look(80, vec![Facts { ended: vec![end.clone()], ..on(vec![], vec![]) }]);
    one.look(90, vec![Facts { ended: vec![end], ..on(vec![], vec![]) }]);
    let records = one.records();
    assert_eq!(records.len(), 1, "{records:?}");
    let times = (records[0].again, records[0].came, records[0].started, records[0].ended, records[0].end);
    assert_eq!(times, (1, Some(NOW - 30), Some(NOW + 66), NOW + 80, End::Passed));
}

#[test]
fn the_rules_would_have_taken_another() {
    let mut one = Try::new("rules", vec![machine()]);
    let run = |id: &str, tree: &str| small(id, "shop", tree, NOW - 500);
    let running = || vec![run("r1", "a"), run("r2", "b")];
    let (old, new) = (small("old", "shop", "c", NOW - 90), small("new", "blog", "d", NOW - 5));
    let room = Some(Room { why: Some(Why::Processors), ..Room::default() });
    let facts = Facts { room, ..on(running(), vec![old.clone(), new.clone()]) };
    let (waiting, _) = one.look(0, vec![facts]);
    // The machine says it of the first one; of the others only that they are not first.
    assert_eq!((waiting[0][0].why, waiting[0][1].why), (Some(Why::Processors), Some(Why::Turn)));
    let start = |job: &Job| Job { since: Some(NOW + 8), ..job.clone() };
    let now = [running(), vec![start(&old)]].concat();
    let (_, day) = one.look(10, vec![on(now.clone(), vec![new.clone()])]);
    // Of blog nothing ran in the last hour.
    assert_eq!((day.judged, day.same), (1, 0));
    let (_, day) = one.look(20, vec![on([now, vec![start(&new)]].concat(), vec![])]);
    assert_eq!((day.judged, day.same), (2, 1));
    one.look(30, vec![on(vec![], vec![])]);
    one.look(200, vec![on(vec![], vec![])]);
    let judged = one.records().into_iter().find(|record| record.tree == "c").unwrap().rules;
    assert_eq!(judged, Some(Judged::Instead("blog".into(), "d".into())));
}

#[test]
fn a_machine_that_says_what_its_jobs_need() {
    let mut one = Try::new("needs", vec![machine()]);
    let needs = |job: Job, usual| Job { mb: Some(700), processors: Some(1.5), expected: usual, ..job };
    let room = Some(Room { places: Some(8), processors: Some(3.0), memory_mb: Some(9000), why: None });
    let running = vec![
        needs(small("r1", "shop", "a", NOW - 40), Some(100)),
        needs(small("r2", "shop", "b", NOW - 40), Some(300)),
    ];
    let waiting = vec![
        needs(small("w1", "shop", "c", NOW - 700), Some(200)),
        needs(small("w2", "shop", "d", NOW - 5), Some(200)),
    ];
    let look = || vec![Facts { room, ..on(running.clone(), waiting.clone()) }];
    let (jobs, _) = one.look(0, look());
    assert_eq!((jobs[0][0].why, jobs[0][0].starts_in, jobs[0][0].late), (Some(Why::Processors), Some(60), true));
    assert_eq!((jobs[0][1].why, jobs[0][1].starts_in, jobs[0][1].late), (Some(Why::Turn), Some(260), false));
    // r1 is over, and the real queue takes its time.
    let after = |started: Vec<Job>, waiting: Vec<Job>| {
        vec![Facts { room, ..on([vec![running[1].clone()], started].concat(), waiting) }]
    };
    one.look(60, after(vec![], waiting.clone()));
    one.look(90, after(vec![], waiting.clone()));
    let w1 = Job { since: Some(NOW + 95), ..waiting[0].clone() };
    one.look(100, after(vec![w1], vec![waiting[1].clone()]));
    one.look(110, after(vec![], vec![waiting[1].clone()]));
    one.look(260, after(vec![], vec![waiting[1].clone()]));
    let record = one.records().into_iter().find(|record| record.tree == "c").unwrap();
    assert_eq!((record.rules_start, record.started), (Some(NOW + 60), Some(NOW + 95)));
}

#[test]
fn a_booking_is_known_and_its_owner_pauses() {
    let mut one = Try::new("booking", vec![queue(), machine()]);
    let booking = Job { kind: JobKind::Booking, ..check("1", "alone", NOW - 100) };
    let facts = || vec![on(vec![booking.clone()], vec![]), on(vec![], vec![small("1", "shop", "a", NOW - 20)])];
    let (waiting, _) = one.look(0, facts());
    assert_eq!(waiting[1][0].why, Some(Why::Booking));
    one.around.paused = true;
    let (waiting, _) = one.look(10, facts());
    assert_eq!(waiting[1][0].why, Some(Why::Paused));
}

#[test]
fn one_that_starts_at_once_has_not_waited() {
    let mut one = Try::new("at-once", vec![machine()]);
    one.look(0, vec![on(vec![small("1", "shop", "a", NOW - 9)], vec![])]);
    let (_, day) =
        one.look(10, vec![on(vec![small("1", "shop", "a", NOW - 9), small("2", "blog", "b", NOW + 3)], vec![])]);
    let waits: Vec<_> = day.projects.iter().map(|one| (&*one.project, one.usual_wait)).collect();
    assert_eq!(waits, [("shop", None), ("blog", Some(0))]);
}

#[test]
fn a_pause_is_no_long_wait() {
    let mut one = Try::new("pause", vec![queue(), machine()]);
    one.around.paused = true;
    let facts = |paused| {
        let told = Job { paused, ..small("1", "shop", "a", NOW - 1000) };
        vec![
            on(vec![], vec![check("1", "shop", NOW - 10)]),
            on(vec![], vec![told, small("2", "shop", "b", NOW - 1000)]),
        ]
    };
    for at in (0..=1200).step_by(10) {
        one.look(at, facts(1200));
    }
    one.around.paused = false;
    let (waiting, _) = one.look(1210, facts(1200));
    // The check came just before the pause; the two others waited a quarter of an hour without one.
    assert_eq!([waiting[0][0].late, waiting[1][0].late, waiting[1][1].late], [false, true, true]);
    let (waiting, _) = one.look(1220, facts(2000));
    assert!(!waiting[1][0].late);
}

#[test]
fn a_sleeping_pc_is_nobodys_wait() {
    let mut one = Try::new("sleep", vec![queue()]);
    let facts = || vec![on(vec![check("1", "shop", NOW - 10)], vec![check("2", "blog", NOW - 5)])];
    one.look(0, facts());
    one.look(10, facts());
    one.look(8000, facts());
    one.look(8010, vec![on(vec![], vec![])]);
    one.look(8200, vec![on(vec![], vec![])]);
    let records = one.records();
    assert_eq!(records.iter().find(|record| record.project == "blog").unwrap().waited_for, [(Why::Check, 10)].into());
}

#[test]
fn a_new_start_goes_on_where_it_was() {
    let mut one = Try::new("restart", vec![machine()]);
    one.around = Around { memory: Some(Memory { total_mb: 32_000, free_mb: 5000 }), busy: Some(7.5), paused: false };
    let end = |id: &str, at| Ended {
        id: id.into(),
        project: "shop".into(),
        at: NOW + at,
        started: Some(NOW + at - 60),
        came: Some(NOW + at - 90),
        result: Outcome::Failed,
        ..Ended::default()
    };
    one.look(100, vec![Facts { ended: vec![end("1", 95)], ..on(vec![], vec![]) }]);
    one.watch = Try::watch(one.folder.0.join("history"), NOW + 200);
    let ended = vec![end("1", 95), end("2", 150)];
    let (_, day) = one.look(200, vec![Facts { ended, ..on(vec![], vec![]) }]);
    assert_eq!((day.projects[0].runs, day.projects[0].usual_wait, day.since), (2, Some(30), Some(NOW + 100)));
    assert_eq!(one.records().iter().map(|record| record.ended).collect::<Vec<_>>(), [NOW + 95, NOW + 150]);
    let moment = Moment { at: NOW + 100, free_mb: Some(5000), busy: Some(7.5), ..Moment::default() };
    assert!(one.lines().contains(&Line::Pc(moment)));
}

#[test]
fn a_small_job_that_vanishes_from_the_line_may_have_run() {
    let mut one = Try::new("vanished", vec![machine()]);
    let line = (1..=5).map(|n| small(&n.to_string(), "shop", "a", NOW - 9)).collect();
    one.look(0, vec![on(vec![], line)]);
    let (_, day) = one.look(10, vec![on(vec![], vec![])]);
    assert_eq!((day.unknown, day.lost), (5, vec![]));
}

#[test]
fn a_missed_answer_ends_nothing_twice() {
    let mut one = Try::new("missed", vec![machine()]);
    let ended: Vec<_> =
        (1..=10).map(|n| Ended { id: n.to_string(), at: NOW + 1, started: Some(NOW), ..Ended::default() }).collect();
    let told = || vec![Facts { ended: ended.clone(), ..on(vec![small("r", "shop", "a", NOW - 9)], vec![]) }];
    for at in [10, 30, 50] {
        one.look(at, told());
        one.look(at + 10, vec![Facts::only(Answer::Off)]);
    }
    let (_, day) = one.look(70, told());
    assert_eq!((day.projects.iter().map(|one| one.runs).sum::<usize>(), day.lost), (11, vec![]));
    assert_eq!(one.records().len(), 10);
}

/// The shared queue has rules of its own, which nobody here knows.
#[test]
fn of_the_queue_only_what_is_known() {
    let mut one = Try::new("known", vec![queue()]);
    let booking = |id: &str, since| Job { kind: JobKind::Booking, ..check(id, "alone", since) };
    // An hour of bookings and a line that our rules would turn around.
    let run = booking("1", NOW - 4000);
    let line = || vec![booking("2", NOW - 50), check("3", "shop", NOW - 800), check("4", "blog", NOW - 5)];
    let known = |jobs: &[Vec<Job>]| jobs[0].iter().map(|job| (job.why, job.starts_in)).collect::<Vec<_>>();
    let (jobs, _) = one.look(0, vec![on(vec![run], line())]);
    let turn = (Some(Why::Turn), None);
    assert_eq!(known(&jobs), [(Some(Why::Booking), None), turn, turn]);
    let (jobs, _) = one.look(10, vec![on(vec![], line())]);
    assert_eq!(known(&jobs), [(None, None), turn, turn]);
    let (jobs, _) = one.look(20, vec![on(vec![Job { expected: Some(100), ..check("5", "shop", NOW + 15) }], line())]);
    assert_eq!(known(&jobs), [(Some(Why::Check), None), turn, turn]);
    one.around.memory = Some(Memory { total_mb: 32_000, free_mb: 16_000 });
    let (jobs, _) = one.look(30, vec![on(vec![], line())]);
    assert_eq!(known(&jobs), [(Some(Why::Memory), None), turn, turn]);
    one.around.paused = true;
    let (jobs, _) = one.look(40, vec![on(vec![], line())]);
    assert_eq!(known(&jobs), [(Some(Why::Paused), None); 3]);
}

#[test]
fn no_forecast_without_the_needs_of_the_jobs() {
    let mut one = Try::new("no-forecast", vec![machine()]);
    let usual = |job: Job| Job { expected: Some(100), ..job };
    let running = (1..=8).map(|n| usual(small(&format!("r{n}"), "shop", &format!("t{n}"), NOW - 40))).collect();
    let waiting = vec![usual(small("1", "shop", "t1", NOW - 5)), usual(small("2", "shop", "t2", NOW - 5))];
    let (jobs, _) = one.look(0, vec![on(running, waiting)]);
    assert_eq!(jobs[0].iter().map(|job| job.starts_in).collect::<Vec<_>>(), [None, None]);
    assert_eq!(jobs[0][1].why, Some(Why::Turn));
}

#[test]
fn a_source_gone_wild_has_an_end() {
    let mut one = Try::new("wild", vec![machine(), queue()]);
    let mut runs = 0;
    for at in 0..100 {
        let new = (0..200).map(|n| small(&format!("{at}-{n}"), "wild", "a", NOW + at * 10)).collect();
        let honest = check(&format!("{}", at / 10), "shop", NOW + at / 10 * 100);
        let (_, day) = one.look(at * 10, vec![on(new, vec![]), on(vec![honest], vec![])]);
        runs = day.projects.iter().find(|one| one.project == "wild").unwrap().runs;
        assert_eq!(day.projects.iter().find(|one| one.project == "shop").unwrap().runs as i64, at / 10 + 1);
    }
    // 200 at once and 5 for each of the 16 minutes, not 20 000.
    assert!((200..300).contains(&runs), "{runs}");
}

#[test]
fn only_the_latest_are_kept_in_memory() {
    let folder = Folder::new("watch-many");
    let journal = || Journal::new(folder.0.clone(), 30, 4_000_000);
    let record = |n| Record { project: "shop".into(), started: Some(NOW), ended: NOW + n, ..Record::default() };
    let lines: Vec<_> = (0..6000).map(|n| Line::Job(record(n / 100))).collect();
    assert!(journal().add(DAY, &lines).unwrap());
    let day = Watch::new(journal(), NOW + 100, Zone(0)).see(NOW + 100, Zone(0), &mut [], Around::default());
    assert_eq!(day.projects[0].runs, 5000);
}

#[test]
fn trouble_with_the_disk_is_told_until_a_line_is_written() {
    let mut one = Try::new("disk", vec![machine()]);
    let history = one.folder.0.join("history");
    std::fs::write(&history, "a file where the folder should be").unwrap();
    let mut works = |at| {
        let mut sources = vec![(machine(), on(vec![], vec![]))];
        one.watch.see(NOW + at, Zone(0), &mut sources, Around::default());
        one.watch.works()
    };
    assert_eq!([0, 10, 20, 50].map(&mut works), [false; 4]);
    std::fs::remove_file(&history).unwrap();
    assert_eq!([55, 60, 70].map(&mut works), [false, true, true]);
}

#[test]
fn a_value_before_a_command_stays_out_of_the_history() {
    for (number, command) in [
        "API_KEY=\"hunter2\" ./deploy prod",
        "API_KEY='hunter2' ./deploy prod",
        "export API_KEY=\"x;hunter2 y\"; ./deploy",
        "env API_KEY=hunter2 ./deploy",
        "./deploy --key hunter2",
        "hunter2",
        "curl https://user:hunter2@example.org/x.sh",
    ]
    .into_iter()
    .enumerate()
    {
        let mut one = Try::new(&format!("value-{number}"), vec![machine()]);
        let job = Job { title: command.into(), work: Some(Work::of(command)), ..small("1", "shop", "a", NOW) };
        one.look(0, vec![on(vec![job], vec![])]);
        one.look(10, vec![on(vec![], vec![])]);
        one.look(200, vec![on(vec![], vec![])]);
        let text = std::fs::read_to_string(one.folder.0.join("history").join(format!("{DAY}.jsonl"))).unwrap();
        assert!(text.contains("\"project\":\"shop\"") && !text.contains("hunter2"), "{command}: {text}");
    }
}

#[test]
fn no_command_gets_into_the_history() {
    let mut one = Try::new("secret", vec![machine()]);
    one.look(
        0,
        vec![on(vec![], vec![Job { way: Way::Urgent, reason: "hunter2".into(), ..small("1", "shop", "a", NOW) }])],
    );
    one.look(10, vec![on(vec![small("1", "shop", "a", NOW + 5)], vec![])]);
    one.look(20, vec![on(vec![], vec![])]);
    one.look(200, vec![on(vec![], vec![])]);
    let text = std::fs::read_to_string(one.folder.0.join("history").join(format!("{DAY}.jsonl"))).unwrap();
    assert!(text.contains(r#""work":"tests""#) && !text.contains("hunter2") && !text.contains("npm"), "{text}");
}
