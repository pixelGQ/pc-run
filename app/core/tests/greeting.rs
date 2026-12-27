//! Greetings of a real machine, look by look, through the reader and into the history. `greeting.json` was made by the machine's own
//! queue, on a clock that was set by hand: one job is cut off and comes again, and then the whole machine starts anew, so that all
//! jobs that are left get new numbers.

use queue_core::clock::Zone;
use queue_core::settings::{Connector, Kind, Machine};
use queue_core::source::greeting::Greeting;
use queue_core::source::{Answer, Source};
use queue_core::watch::{Around, Watch};
use queue_engine::history::{End, Line, Lost, Record};
use queue_engine::journal::Journal;
use serde_json::{Value, json};
use std::collections::BTreeSet;
use std::io::{Read, Write};
use std::net::TcpListener;
use std::thread;

mod common;
use common::Folder;

const START: i64 = 1_798_027_200;

/// One answer for each connection; null is a machine that is off.
fn relay(answers: Vec<Value>) -> Machine {
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let port = listener.local_addr().unwrap().port();
    thread::spawn(move || {
        for answer in answers {
            let (mut peer, _) = listener.accept().unwrap();
            if !answer.is_null() {
                let json = answer.to_string();
                peer.write_all(&[&b"H"[..], &(json.len() as u32).to_be_bytes(), json.as_bytes()].concat()).unwrap();
                let _ = peer.read(&mut [0]);
            }
        }
    });
    Machine { port, project: "shop".into(), owners: vec![("blog-".into(), "blog".into())], memory_mb: None }
}

/// The history after these answers, one for each time.
fn history(name: &str, looks: Vec<(i64, Value)>) -> Vec<Record> {
    let (times, answers): (Vec<_>, Vec<_>) = looks.into_iter().unzip();
    let machine = relay(answers);
    let connector = Connector { name: "Machine".into(), kind: Kind::Greeting(machine.clone()) };
    let folder = Folder::new(name);
    let journal = || Journal::new(folder.0.join("history"), 30, 100_000);
    let (mut reader, mut watch) = (Greeting::new(machine), Watch::new(journal(), START, Zone(0)));
    for at in times {
        let mut sources = [(connector.clone(), reader.read(START + at))];
        watch.see(START + at, Zone(0), &mut sources, Around::default());
    }
    let job = |line| if let Line::Job(record) = line { Some(record) } else { None };
    journal().read("2026-12-23").into_iter().filter_map(job).collect()
}

fn runs(n: u64, age: i64) -> Value {
    json!({"n": n, "owner": "a", "title": "npm test", "state": "running", "age_s": age, "waited_s": 5})
}

#[test]
fn a_cut_job_is_written_once_when_the_machine_stays_off() {
    let cut = |ago: i64| json!([{"n": 1, "owner": "a", "title": "npm test", "ran_s": 30, "waited_s": 5, "ago_s": ago, "end": "none", "why": "taken-back"}]);
    let mut looks = vec![
        (0, json!({"boot": "k", "jobs": [runs(1, 20)], "ended": []})),
        (10, json!({"boot": "k", "jobs": [], "ended": cut(1)})),
    ];
    looks.extend((2..30).map(|n| (n * 10, Value::Null)));
    looks.extend((30..60).map(|n| (n * 10, json!({"boot": "k", "jobs": [], "ended": cut(n * 10 - 9)}))));
    let records = history("cut-once", looks);
    assert_eq!(records.iter().map(|one| one.end).collect::<Vec<_>>(), [End::Unknown]);
}

#[test]
fn a_cut_job_that_does_not_come_back_has_no_result() {
    // Looks are not exactly ten seconds apart.
    for step in [7, 10, 13, 29, 60] {
        let cut = |ago: i64| json!([{"n": 1, "owner": "a", "title": "npm test", "ran_s": 30, "ago_s": ago, "end": "none", "why": "memory"}]);
        let mut looks = vec![(0, json!({"boot": "k", "jobs": [runs(1, 20)], "ended": []}))];
        looks.extend((1..60).map(|n| (n * step, json!({"boot": "k", "jobs": [], "ended": cut(n * step - 1)}))));
        let records = history(&format!("cut-{step}"), looks);
        assert_eq!(records.iter().map(|one| one.lost).collect::<Vec<_>>(), [Some(Lost::Memory)], "{step}");
    }
}

#[test]
fn a_clock_that_jumps_is_no_new_beginning() {
    // Set ahead by half a minute, and asleep for an hour: the job itself ran ten seconds longer each time.
    let look = |at, age| (at, json!({"boot": "k", "jobs": [runs(1, age)], "ended": []}));
    let mut looks = vec![look(0, 20), look(10, 30), look(50, 40), look(3650, 50), look(3660, 60)];
    looks.push((3670, json!({"boot": "k", "jobs": [], "ended": [{"n": 1, "ago_s": 1, "end": "passed"}]})));
    let records = history("clock", looks);
    let said: Vec<_> = records.iter().map(|one| (one.again, one.started, one.end)).collect();
    assert_eq!(said, [(0, Some(START - 20), End::Passed)]);
}

#[test]
fn five_jobs_stay_five() {
    let looks: Vec<Value> = serde_json::from_str(include_str!("greeting.json")).unwrap();
    let machine = relay(looks.iter().map(|look| look["greeting"].clone()).collect());
    let connector = Connector { name: "Machine".into(), kind: Kind::Greeting(machine.clone()) };
    let folder = Folder::new("greeting");
    let journal = || Journal::new(folder.0.join("history"), 30, 100_000);
    let mut reader = Greeting::new(machine);
    let mut watch = Watch::new(journal(), START, Zone(0));
    let mut ids = BTreeSet::new();
    let mut runs = 0;
    for look in &looks {
        let now = look["now"].as_i64().unwrap();
        let facts = reader.read(now);
        assert_eq!(facts.answer == Answer::Off, look["greeting"].is_null());
        assert!(!format!("{facts:?}").contains("hunter2"));
        ids.extend(facts.running.iter().chain(&facts.waiting).map(|job| job.id.clone()));
        let mut sources = [(connector.clone(), facts)];
        let day = watch.see(now, Zone(0), &mut sources, Around::default());
        runs = day.projects.iter().map(|one| one.runs).sum();
        let [(_, facts)] = sources;
        if now == START + 20 {
            // It came five minutes before the clock began, and nearly all that time was a pause.
            let lint = &facts.waiting[0];
            assert_eq!((lint.since, lint.paused, lint.late), (Some(START - 300), 290, false));
            assert_eq!(lint.why, Some(queue_engine::ticket::Why::Place));
            // It knows what each job needs, and one of those that run is of unknown length.
            assert!(facts.running.iter().all(|job| job.mb.is_some() && job.processors.is_some()));
        }
    }
    assert_eq!((ids.len(), runs), (5, 5), "{ids:?}");
    let job = |line| if let Line::Job(record) = line { Some(record) } else { None };
    let records: Vec<Record> = journal().read("2026-12-23").into_iter().filter_map(job).collect();
    let mut said: Vec<_> = records
        .iter()
        .map(|one| (&*one.tree, &*one.work, one.came.unwrap() - START, one.again, one.end, one.lost))
        .collect();
    said.sort_by_key(|one| (one.0, one.1, one.2));
    let expected = [
        ("blog-comments", "style", -300, 1, End::NoResult, Some(Lost::Time)),
        ("blog-comments", "types", 9, 0, End::Failed, None),
        ("shop-cart", "command", 9, 1, End::Passed, None),
        ("shop-cart", "tests", 0, 0, End::Passed, None),
        ("shop-search", "script release.sh", 5, 1, End::Passed, None),
    ];
    assert_eq!(said, expected);
    // What ran before a new beginning does not count as its run.
    let deploy = records.iter().find(|one| one.work == "command").unwrap();
    assert_eq!((deploy.started.unwrap() - START, deploy.ended - START), (105, 205));
}
