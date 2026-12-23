//! Prints pictures made from recorded answers, in the same form as `scenes`: `recorded <file.json>`.
//! The answers go through the program's own readers; `recorded.json` beside this file shows the form with made-up names.
//! `settings` is a settings file. Each scene has `now`, `queue` (the files of the folder with their times, or null for a
//! folder that cannot be read), `greeting` (the JSON a test machine sends, or null while it is off), `free_mb`, `pause`.

use queue_core::board::{Board, Reading};
use queue_core::pause::Pause;
use queue_core::settings::{Kind, Machine, Settings};
use queue_core::source::greeting::Greeting;
use queue_core::source::queue::{Holder, Seen, facts};
use queue_core::source::{Answer, Facts, Memory, Source};
use queue_core::{Seconds, utc};
use serde_json::{Value, json};
use std::collections::BTreeMap;
use std::io::{Read, Write};
use std::net::TcpListener;
use std::thread;

fn main() {
    let file = std::env::args().nth(1).expect("recorded <file.json>");
    let file: Value = serde_json::from_str(&std::fs::read_to_string(file).expect("the file")).expect("JSON");
    let settings = Settings::parse(&file["settings"].to_string());
    assert!(settings.problems.is_empty(), "{:?}", settings.problems);
    let scenes = file["scenes"].as_object().expect("scenes");
    let pictures: BTreeMap<_, _> = scenes.iter().map(|(name, scene)| (name, picture(&settings, scene))).collect();
    println!("{}", json!(pictures));
}

fn picture(settings: &Settings, scene: &Value) -> Value {
    let now = time(&scene["now"]);
    let sources = settings.sources.iter().map(|source| {
        let facts = match &source.kind {
            Kind::Queue { .. } => queue(&scene["queue"], now),
            Kind::Greeting(machine) => greeting(machine, &scene["greeting"], now),
            Kind::Status { .. } => Facts::only(Answer::On),
        };
        (source.clone(), facts)
    });
    let memory = Memory { total_mb: 32_600, free_mb: scene["free_mb"].as_u64().expect("free_mb") };
    let memory = Facts { memory: Some(memory), ..Facts::only(Answer::On) };
    let mut picture = Board::default().merge(settings, now, Reading { sources: sources.collect(), memory });
    picture.set_pause(Pause::parse(&scene["pause"].to_string()).filter(|pause| pause.holds(now)));
    json!(picture)
}

/// Times as Windows writes them, `2026-01-31T10:00:00.1234567Z`.
fn time(value: &Value) -> Seconds {
    value.as_str().and_then(utc::parse).expect("a time in UTC")
}

fn queue(files: &Value, now: Seconds) -> Facts {
    let Some(files) = files.as_array() else { return Facts::only(Answer::Failed) };
    let files: Vec<Seen> = files
        .iter()
        .map(|file| Seen {
            name: file["Name"].as_str().expect("Name").into(),
            created: time(&file["CreationTimeUtc"]),
            written: time(&file["LastWriteTimeUtc"]),
            holder: Holder::Job,
        })
        .collect();
    facts(&files, now)
}

/// The real reader asks a port at which the recorded answer waits.
fn greeting(machine: &Machine, answer: &Value, now: Seconds) -> Facts {
    let listener = TcpListener::bind("127.0.0.1:0").expect("a port");
    let port = listener.local_addr().expect("its number").port();
    let json = answer.to_string();
    let answers = !answer.is_null();
    let server = thread::spawn(move || {
        let (mut peer, _) = listener.accept().expect("the reader");
        if answers {
            peer.write_all(&[&b"H"[..], &(json.len() as u32).to_be_bytes(), json.as_bytes()].concat()).expect("sent");
            let _ = peer.read(&mut [0]);
        }
    });
    let facts = Greeting::new(Machine { port, ..machine.clone() }).read(now);
    server.join().expect("the answer");
    facts
}
