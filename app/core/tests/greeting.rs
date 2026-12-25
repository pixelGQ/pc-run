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
use serde_json::Value;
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
