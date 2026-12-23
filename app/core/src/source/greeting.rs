//! A test machine behind a port of this PC, 127.0.0.1. It greets every connection with one frame: the letter `H`, the length in
//! 4 bytes, big-endian, and JSON with `running` and `queued`, lists of lines such as `owner: title, 12 s` and
//! `owner: title, waiting 12 s`. Nothing is sent to it. Nobody there or no whole frame within three seconds: it is off.

use super::{Answer, DETAIL, Facts, Job, MAX_JOBS, Share, Source, TITLE};
use crate::settings::Machine;
use crate::{Seconds, text};
use serde_json::Value;
use std::io::{self, Read};
use std::net::{Ipv4Addr, SocketAddr, TcpStream};
use std::time::{Duration, Instant};

const PATIENCE: Duration = Duration::from_secs(3);
const MAX_FRAME: usize = 256 * 1024;
/// The lines hold whole seconds since the start, so the start wanders a little from reading to reading.
const SAME_START: Seconds = 5;

pub struct Greeting {
    machine: Machine,
    patience: Duration,
    known: Vec<Job>,
    number: u64,
}

impl Greeting {
    pub fn new(machine: Machine) -> Self {
        Self { machine, patience: PATIENCE, known: Vec::new(), number: 0 }
    }

    fn jobs(&mut self, list: Option<&Value>, now: Seconds) -> Option<Vec<Job>> {
        let Some(list) = list else { return Some(Vec::new()) };
        let lines = list.as_array()?.iter().take(MAX_JOBS);
        Some(lines.filter_map(Value::as_str).map(|line| self.job(line, now)).collect())
    }

    /// One line becomes a job; one that was there before keeps its number and its start.
    fn job(&mut self, line: &str, now: Seconds) -> Job {
        let (owner, title, age) = split(line);
        // A command that begins with the shell's empty `:` carries its name behind it.
        let (title, detail) = (text::clean(title.trim_start_matches([':', ' ']), TITLE), text::clean(owner, DETAIL));
        let since = age.map(|age| now - age);
        let same = |job: &Job| {
            job.title == title
                && job.detail == detail
                && match (job.since, since) {
                    (Some(before), Some(start)) => (before - start).abs() <= SAME_START,
                    (before, start) => before == start,
                }
        };
        if let Some(place) = self.known.iter().position(same) {
            return self.known.swap_remove(place);
        }
        self.number += 1;
        Job { id: self.number.to_string(), project: self.project(&detail), title, detail, since, ..Job::default() }
    }
}

impl Greeting {
    fn project(&self, owner: &str) -> String {
        let Machine { owners, project, .. } = &self.machine;
        owners.iter().find(|(start, _)| owner.starts_with(&**start)).map_or(project, |(_, project)| project).clone()
    }
}

impl Source for Greeting {
    fn read(&mut self, now: Seconds) -> Facts {
        let Ok(frame) = greeting(self.machine.port, self.patience) else {
            self.known.clear();
            return Facts::only(Answer::Off);
        };
        let Some(hello) = frame.and_then(|data| serde_json::from_slice::<Value>(&data).ok()) else {
            return Facts::only(Answer::Failed);
        };
        let lists = (self.jobs(hello.get("running"), now), self.jobs(hello.get("queued"), now));
        let (Some(running), Some(waiting)) = lists else { return Facts::only(Answer::Failed) };
        self.known = running.iter().chain(&waiting).cloned().collect();
        let Machine { project, memory_mb, .. } = &self.machine;
        let holds = memory_mb.iter().map(|mb| Share { project: project.clone(), mb: (*mb).into() }).collect();
        Facts { running, waiting, holds, ..Facts::only(Answer::On) }
    }
}

/// `owner: title, 12 s`: the owner holds no colon, the title may hold anything.
fn split(line: &str) -> (&str, &str, Option<Seconds>) {
    let (owner, rest) = line.split_once(": ").unwrap_or(("", line));
    let age = rest.rsplit_once(", ").and_then(|(title, end)| {
        let end = end.strip_prefix("waiting ").unwrap_or(end);
        let age: u32 = end.strip_suffix(" s")?.parse().ok()?;
        Some((title, Seconds::from(age)))
    });
    match age {
        Some((title, age)) => (owner, title, Some(age)),
        None => (owner, rest, None),
    }
}

/// An error when nobody answers, None when the answer is not the agreed frame.
fn greeting(port: u16, patience: Duration) -> io::Result<Option<Vec<u8>>> {
    let end = Instant::now() + patience;
    let address = SocketAddr::from((Ipv4Addr::LOCALHOST, port));
    let mut stream = TcpStream::connect_timeout(&address, patience)?;
    let mut head = [0; 5];
    fill(&mut stream, &mut head, end)?;
    let size = u32::from_be_bytes([head[1], head[2], head[3], head[4]]) as usize;
    if head[0] != b'H' || size > MAX_FRAME {
        return Ok(None);
    }
    let mut data = vec![0; size];
    fill(&mut stream, &mut data, end)?;
    Ok(Some(data))
}

/// Like `read_exact`, with one end of the time for all of it: a peer that drips bytes does not hold us up.
fn fill(stream: &mut TcpStream, mut buffer: &mut [u8], end: Instant) -> io::Result<()> {
    while !buffer.is_empty() {
        let left = end.saturating_duration_since(Instant::now());
        if left.is_zero() {
            return Err(io::ErrorKind::TimedOut.into());
        }
        stream.set_read_timeout(Some(left))?;
        match stream.read(buffer) {
            Ok(0) => return Err(io::ErrorKind::UnexpectedEof.into()),
            Ok(count) => buffer = &mut buffer[count..],
            Err(error) if error.kind() == io::ErrorKind::Interrupted => {}
            Err(error) => return Err(error),
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::Write;
    use std::net::TcpListener;
    use std::thread;

    /// A relay that gives one answer after the other, one for each connection.
    fn relay(answers: Vec<Vec<u8>>) -> Greeting {
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let port = listener.local_addr().unwrap().port();
        thread::spawn(move || {
            for answer in answers {
                let (mut peer, _) = listener.accept().unwrap();
                peer.write_all(&answer).unwrap();
                let _ = peer.read(&mut [0]); // the viewer closes first
            }
        });
        let owners = vec![("blog-".into(), "blog".into())];
        let machine = Machine { port, project: "shop".into(), owners, memory_mb: Some(5120) };
        Greeting { patience: Duration::from_millis(300), ..Greeting::new(machine) }
    }

    fn frame(json: &str) -> Vec<u8> {
        let mut frame = vec![b'H'];
        frame.extend((json.len() as u32).to_be_bytes());
        frame.extend(json.as_bytes());
        frame
    }

    #[test]
    fn jobs_and_memory() {
        let mut machine = relay(vec![frame(
            r#"{"version":"x","slots":4,"running":["tree-a: npm run test, unit, 48 s"],"waiting":1,
            "queued":["tree-b: npx tsc, waiting 125 s"],"processors":8}"#,
        )]);
        let facts = machine.read(1000);
        assert_eq!(facts.answer, Answer::On);
        assert_eq!(facts.holds, [Share { project: "shop".into(), mb: 5120 }]);
        let (run, wait) = (&facts.running[0], &facts.waiting[0]);
        assert_eq!(
            (&*run.project, &*run.title, &*run.detail, run.since),
            ("shop", "npm run test, unit", "tree-a", Some(952))
        );
        assert_eq!((&*wait.title, &*wait.detail, wait.since), ("npx tsc", "tree-b", Some(875)));
    }

    #[test]
    fn owners_tell_the_project() {
        let lines = r#"{"running":["blog-comments: t, 1 s","tree: t, 1 s","my-blog-x: : t, 1 s","blog-"]}"#;
        let jobs = relay(vec![frame(lines)]).read(1000).running;
        assert_eq!(jobs.iter().map(|job| &*job.project).collect::<Vec<_>>(), ["blog", "shop", "shop", "shop"]);
        assert_eq!((&*jobs[2].title, &*jobs[2].detail), ("t", "my-blog-x"));
    }

    #[test]
    fn a_job_keeps_its_number_and_start() {
        let both = r#"{"running":["a: t, 10 s","a: t, 2 s"]}"#;
        let mut machine = relay(vec![frame(both), frame(r#"{"running":["a: t, 11 s","a: t, 100 s"]}"#)]);
        let first = machine.read(1000).running;
        assert_ne!(first[0].id, first[1].id);
        let second = machine.read(1002).running;
        assert_eq!((&second[0].id, second[0].since), (&first[0].id, Some(990)));
        assert!(first.iter().all(|job| job.id != second[1].id));
    }

    #[test]
    fn hostile_texts() {
        let line = format!("a\\u0000\\u202e: <img src=x onerror=alert(1)>\\r\\n{}, 5 s", "x".repeat(3000));
        let mut machine = relay(vec![frame(&format!(r#"{{"running":["{line}","no form at all","",7]}}"#))]);
        let jobs = machine.read(1000).running;
        assert_eq!(jobs.len(), 3);
        assert_eq!(jobs[0].detail, "a");
        assert_eq!(jobs[0].title.chars().count(), TITLE);
        assert!(jobs[0].title.starts_with("<img src=x onerror=alert(1)> xxx"));
        assert_eq!((&*jobs[1].title, jobs[1].since), ("no form at all", None));
    }

    #[test]
    fn off_and_failed() {
        let mut huge = vec![b'H'];
        huge.extend(u32::MAX.to_be_bytes());
        for (answer, expected) in [
            (Vec::new(), Answer::Off),                               // says nothing
            (frame(r#"{"running":[]}"#)[..9].to_vec(), Answer::Off), // stops in the middle
            (b"HTTP/1.1 400 Bad Request".to_vec(), Answer::Failed),
            (b"SSH-2.0-x".to_vec(), Answer::Failed),
            (huge, Answer::Failed),
            (frame("{"), Answer::Failed),
            (frame(r#"{"running":"none"}"#), Answer::Failed),
            (frame("{}"), Answer::On),
        ] {
            let clock = Instant::now();
            assert_eq!(relay(vec![answer.clone()]).read(1000).answer, expected, "{answer:?}");
            assert!(clock.elapsed() < Duration::from_secs(2));
        }
        // Nobody listens: a port that was free a moment ago.
        let port = TcpListener::bind("127.0.0.1:0").unwrap().local_addr().unwrap().port();
        assert_eq!(Greeting::new(Machine { port, ..Machine::default() }).read(0).answer, Answer::Off);
    }
}
