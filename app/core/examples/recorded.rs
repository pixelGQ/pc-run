//! Prints pictures made from recorded answers, in the same form as `scenes`: `recorded <file.json>`.
//! The answers go through the program's own readers; `recorded.json` beside this file shows the form with made-up names.
//! `settings` is a settings file. Each scene has `now`, `queue` (the files of the folder with their times, or null for a
//! folder that cannot be read), `greeting` (the JSON a test machine sends, or null while it is off), `free_mb`, `pause`.
//! A scene can also be a list of such looks, one after the other. HISTORY names a folder that keeps what was written.

use queue_core::board::{Board, Picture, Reading};
use queue_core::clock::Zone;
use queue_core::pause::Pause;
use queue_core::settings::{Connector, Kind, Machine, Settings};
use queue_core::source::greeting::Greeting;
use queue_core::source::queue::{Holder, Seen, facts};
use queue_core::source::{Answer, Facts, Memory, Source};
use queue_core::watch::{Around, Watch};
use queue_core::{Seconds, utc};
use queue_engine::journal::Journal;
use serde_json::{Value, json};
use std::collections::BTreeMap;
use std::io::{Read, Write};
use std::net::TcpListener;
use std::path::PathBuf;
use std::thread;

fn main() {
    let file = std::env::args().nth(1).expect("recorded <file.json>");
    let file: Value = serde_json::from_str(&std::fs::read_to_string(file).expect("the file")).expect("JSON");
    let settings = Settings::parse(&file["settings"].to_string());
    assert!(settings.problems.is_empty(), "{:?}", settings.problems);
    let scenes = file["scenes"].as_object().expect("scenes");
    let pictures: BTreeMap<_, _> = scenes.iter().map(|(name, scene)| (name, picture(&settings, name, scene))).collect();
    println!("{}", json!(pictures));
}

/// The picture after the last look. All looks of a scene go through one watcher, as in the running program.
fn picture(settings: &Settings, name: &str, scene: &Value) -> Value {
    let kept = std::env::var_os("HISTORY").map(PathBuf::from);
    let folder = kept.clone().unwrap_or_else(|| std::env::temp_dir().join(format!("recorded-{}", std::process::id())));
    let journal = Journal::new(folder.join(name), 30, 4 * 1024 * 1024);
    let looks = scene.as_array().map_or(std::slice::from_ref(scene), Vec::as_slice);
    let mut watch = Watch::new(journal, time(&looks[0]["now"]), Zone(0));
    let mut readers = settings.sources.iter().map(Reader::new).collect::<Vec<_>>();
    let mut board = Board::default();
    let mut picture = Picture::default();
    for look in looks {
        let now = time(&look["now"]);
        let facts = readers.iter_mut().map(|reader| reader.read(look, now));
        let mut sources: Vec<_> = settings.sources.iter().cloned().zip(facts).collect();
        let memory = Memory { total_mb: 32_600, free_mb: look["free_mb"].as_u64().expect("free_mb") };
        let pause = Pause::parse(&look["pause"].to_string()).filter(|pause| now < pause.end());
        let around = Around { memory: Some(memory), busy: None, paused: pause.is_some() };
        let today = Some(watch.see(now, Zone(0), &mut sources, around));
        let memory = Facts { memory: Some(memory), ..Facts::only(Answer::On) };
        picture = board.merge(settings, now, Reading { sources, memory, today });
        picture.set_pause(pause);
    }
    if kept.is_none() {
        let _ = std::fs::remove_dir_all(folder);
    }
    json!(picture)
}

enum Reader {
    Queue,
    Greeting(Box<Relay>),
    Other,
}

impl Reader {
    fn new(source: &Connector) -> Self {
        match &source.kind {
            Kind::Queue { .. } => Self::Queue,
            Kind::Greeting(machine) => Self::Greeting(Box::new(Relay::new(machine))),
            Kind::Status { .. } => Self::Other,
        }
    }

    fn read(&mut self, look: &Value, now: Seconds) -> Facts {
        match self {
            Self::Queue => queue(&look["queue"], now),
            Self::Greeting(relay) => relay.read(&look["greeting"], now),
            Self::Other => Facts::only(Answer::On),
        }
    }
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
struct Relay {
    listener: TcpListener,
    reader: Greeting,
}

impl Relay {
    fn new(machine: &Machine) -> Self {
        let listener = TcpListener::bind("127.0.0.1:0").expect("a port");
        let port = listener.local_addr().expect("its number").port();
        Self { listener, reader: Greeting::new(Machine { port, ..machine.clone() }) }
    }

    fn read(&mut self, answer: &Value, now: Seconds) -> Facts {
        let Self { listener, reader } = self;
        thread::scope(|scope| {
            scope.spawn(|| {
                let (mut peer, _) = listener.accept().expect("the reader");
                if !answer.is_null() {
                    let json = answer.to_string();
                    let frame = [&b"H"[..], &(json.len() as u32).to_be_bytes(), json.as_bytes()].concat();
                    peer.write_all(&frame).expect("sent");
                    let _ = peer.read(&mut [0]);
                }
            });
            reader.read(now)
        })
    }
}
