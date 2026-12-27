//! A test machine behind a port of this PC, 127.0.0.1. It greets every connection with one frame: the letter `H`, the length in
//! 4 bytes, big-endian, and JSON; `docs/greeting.md` has its keys. Nothing is sent to it. Nobody there or no whole frame within
//! three seconds: it is off.
//!
//! The JSON always has `running` and `queued`, lists of lines for people. A machine that also sends `jobs` and `ended` says more
//! exactly the same, and how each job ended; then the lines are not read.

use super::work::Work;
use super::{Answer, DETAIL, Ended, Facts, Job, MAX_JOBS, Outcome, Room, Share, Source, TITLE};
use crate::settings::{MAX_MB, Machine};
use crate::{Seconds, text};
use queue_engine::history::Lost;
use queue_engine::ticket::{Way, Why};
use serde::Deserialize;
use serde_json::Value;
use std::collections::BTreeMap;
use std::io::{self, Read};
use std::net::{Ipv4Addr, SocketAddr, TcpStream};
use std::time::{Duration, Instant};

const PATIENCE: Duration = Duration::from_secs(3);
const MAX_FRAME: usize = 256 * 1024;
/// The lines hold whole seconds since the start, so the start wanders a little from reading to reading.
const SAME_START: Seconds = 5;
/// Whoever begins again says how long he has waited in all, so the arrival stays the same but for the time on the way.
const SAME_ARRIVAL: Seconds = 20;
/// The same when the machine had to start first: that and the sending come on top.
const ARRIVAL_AFTER_A_START: Seconds = 90;
/// A job that had to begin again comes back into the line within this time, also when the whole machine starts anew.
const COMES_BACK: Seconds = 120;

pub struct Greeting {
    machine: Machine,
    patience: Duration,
    /// The jobs of the last answer, whether they ran, and when that was.
    known: Vec<Known>,
    known_at: Seconds,
    /// Those that are not there any more, and since when.
    gone: Vec<(Known, Seconds)>,
    /// The job behind each number that the machine gave, now and at the answer before: one that begins again gets a new number.
    names: BTreeMap<String, Known>,
    names_before: BTreeMap<String, Known>,
    /// What was told about ends, by the machine's number and as it was understood the first time. None: that job began again.
    ended: BTreeMap<String, Option<Ended>>,
    number: u64,
}

#[derive(Clone)]
struct Known {
    job: Job,
    runs: bool,
    /// The start of the machine at which it was seen.
    boot: String,
}

impl Known {
    fn arrived(&self) -> Option<Seconds> {
        if self.runs { self.job.came } else { self.job.since }
    }
}

/// A line taken apart, or an entry of `jobs`.
struct Heard<'a> {
    owner: &'a str,
    way: Way,
    reason: &'a str,
    command: &'a str,
    age: Option<Seconds>,
    paused: Seconds,
}

#[derive(Deserialize)]
struct Entry {
    n: u64,
    #[serde(default)]
    title: String,
    #[serde(default)]
    owner: String,
    state: String,
    age_s: f64,
    #[serde(default)]
    waited_s: Option<f64>,
    #[serde(default)]
    pause_s: f64,
    usual_s: Option<f64>,
    mb: Option<f64>,
    processors: Option<f64>,
    #[serde(default)]
    way: Way,
    #[serde(default)]
    reason: String,
}

#[derive(Deserialize)]
struct EndedEntry {
    n: u64,
    #[serde(default)]
    title: String,
    #[serde(default)]
    owner: String,
    waited_s: Option<f64>,
    ran_s: Option<f64>,
    ago_s: f64,
    end: String,
    #[serde(default)]
    why: String,
}

impl Greeting {
    pub fn new(machine: Machine) -> Self {
        Self {
            machine,
            patience: PATIENCE,
            known: Vec::new(),
            known_at: 0,
            gone: Vec::new(),
            names: BTreeMap::new(),
            names_before: BTreeMap::new(),
            ended: BTreeMap::new(),
            number: 0,
        }
    }

    fn project(&self, owner: &str) -> String {
        let Machine { owners, project, .. } = &self.machine;
        owners.iter().find(|(start, _)| owner.starts_with(&**start)).map_or(project, |(_, project)| project).clone()
    }

    fn job(&self, heard: &Heard<'_>, now: Seconds) -> Job {
        let (owner, title) = (text::clean(heard.owner, DETAIL), text::clean(heard.command, TITLE));
        Job {
            project: self.project(&owner),
            work: Some(Work::of(&title)),
            title,
            detail: owner,
            reason: text::clean(heard.reason, DETAIL),
            way: heard.way,
            since: heard.age.map(|age| now - age - heard.paused),
            paused: heard.paused,
            ..Job::default()
        }
    }

    /// The jobs of the last answer, unless that was too long ago. An answer that was missed in between says nothing.
    fn recall(&mut self, now: Seconds) -> Vec<Known> {
        let is_recent = |at: Seconds| (0..=COMES_BACK).contains(&(now - at));
        self.gone.retain(|(_, at)| is_recent(*at));
        let known = std::mem::take(&mut self.known);
        if is_recent(std::mem::replace(&mut self.known_at, now)) { known } else { Vec::new() }
    }

    fn remember(&mut self, running: &[Job], waiting: &[Job]) {
        let one = |job: &Job, runs| Known { job: job.clone(), runs, boot: String::new() };
        let keep = |jobs: &[Job], runs| jobs.iter().map(|job| one(job, runs)).collect::<Vec<_>>();
        self.known = [keep(running, true), keep(waiting, false)].concat();
    }

    /// Lines have no numbers, so a job is known again by its words and its times.
    fn read_lines(&mut self, hello: &Value, now: Seconds) -> Option<(Vec<Job>, Vec<Job>)> {
        let lines = |name: &str| -> Option<Vec<Job>> {
            let Some(list) = hello.get(name) else { return Some(Vec::new()) };
            let lines = list.as_array()?.iter().take(MAX_JOBS).filter_map(Value::as_str);
            Some(lines.map(|line| self.job(&split(line), now)).collect())
        };
        let (mut running, mut waiting) = (lines("running")?, lines("queued")?);
        let mut known = self.recall(now);
        let near = |a: Option<Seconds>, b: Option<Seconds>| match (a, b) {
            (Some(a), Some(b)) => (a - b).abs() <= SAME_START,
            (a, b) => a == b,
        };
        // First those that are where they were, then those that got their turn, then those that came back.
        for (jobs, runs) in [(&mut running, true), (&mut waiting, false)] {
            for job in jobs {
                let same = |one: &Known| one.runs == runs && is_same(&one.job, job) && near(one.job.since, job.since);
                if let Some(place) = known.iter().position(same) {
                    let Known { job: before, .. } = known.remove(place);
                    (job.id, job.since, job.came) = (before.id, before.since, before.came);
                }
            }
        }
        for job in running.iter_mut().filter(|job| job.id.is_empty()) {
            if let Some(place) = known.iter().position(|one| !one.runs && is_same(&one.job, job)) {
                let Known { job: before, .. } = known.remove(place);
                (job.id, job.came, job.paused) = (before.id, before.since, before.paused);
            }
        }
        self.gone.extend(known.into_iter().map(|one| (one, now)));
        for job in waiting.iter_mut().filter(|job| job.id.is_empty()) {
            // One that ran came before it started; a new job with the same words comes later.
            let back = |(one, _): &(Known, Seconds)| {
                let came_before = one.runs && job.since.is_some_and(|came| Some(came) < one.job.since);
                is_same(&one.job, job) && (came_before || !one.runs && near(one.job.since, job.since))
            };
            if let Some(place) = self.gone.iter().position(back) {
                job.id = self.gone.remove(place).0.job.id;
            }
        }
        for job in running.iter_mut().chain(&mut waiting).filter(|job| job.id.is_empty()) {
            self.number += 1;
            job.id = self.number.to_string();
        }
        self.remember(&running, &waiting);
        Some((running, waiting))
    }

    /// None when the machine does not send them.
    fn read_entries(&mut self, hello: &Value, boot: &str, now: Seconds) -> Option<(Vec<Job>, Vec<Job>)> {
        let (mut running, mut waiting) = (Vec::new(), Vec::new());
        hello.get("jobs")?.as_array()?;
        for entry in entries::<Entry>(hello, "jobs").take(2 * MAX_JOBS) {
            let heard = Heard {
                owner: &entry.owner,
                way: entry.way,
                reason: &entry.reason,
                command: &entry.title,
                age: seconds(Some(entry.age_s)),
                paused: 0,
            };
            let runs = entry.state == "running";
            // Neither the age of a waiting job nor `waited_s` holds the time of a pause.
            let paused = seconds(Some(entry.pause_s)).unwrap_or(0);
            let since = seconds(Some(entry.age_s)).map(|age| now - age - if runs { 0 } else { paused });
            let waited = seconds(entry.waited_s).filter(|_| runs);
            let job = Job {
                id: format!("{boot}-{}", entry.n),
                since,
                came: since.zip(waited).map(|(since, waited)| since - waited - paused),
                paused,
                expected: seconds(entry.usual_s).and_then(|usual| usual.try_into().ok()),
                mb: seconds(entry.mb).map(|mb| mb as u64),
                processors: entry.processors.filter(|count| (0.0..=1024.0).contains(count)),
                ..self.job(&heard, now)
            };
            if runs { running.push(job) } else { waiting.push(job) }
        }
        running.truncate(MAX_JOBS);
        waiting.truncate(MAX_JOBS);
        self.name(hello, boot, &mut running, &mut waiting, now);
        Some((running, waiting))
    }

    /// Finds the job behind each new number: the one with the same words and the same arrival that is not there any more, unless
    /// the machine says that it ended for good. So a job that is cut off, or whose machine starts anew, stays one job.
    fn name(&mut self, hello: &Value, boot: &str, running: &mut [Job], waiting: &mut [Job], now: Seconds) {
        let known = self.recall(now);
        self.names_before = std::mem::take(&mut self.names);
        let before = &self.names_before;
        let over: Vec<&String> = entries::<EndedEntry>(hello, "ended")
            .filter(|entry| !entry.may_begin_again())
            .filter_map(|entry| before.get(&format!("{boot}-{}", entry.n)))
            .map(|one| &one.job.id)
            .collect();
        let there = running.iter().chain(waiting.iter()).filter_map(|job| before.get(&job.id));
        let there: Vec<&String> = there.map(|one| &one.job.id).collect();
        let left = |one: &Known| !there.contains(&&one.job.id) && !over.contains(&&one.job.id);
        self.gone.extend(known.into_iter().filter(left).map(|one| (one, now)));
        for (jobs, runs) in [(&mut *running, true), (&mut *waiting, false)] {
            for job in jobs {
                let number = job.id.clone();
                if let Some(before) = self.names_before.get(&number) {
                    job.id.clone_from(&before.job.id);
                    // The same number is the same try: its times stay, also when a clock was set or the PC slept.
                    if before.runs == runs {
                        (job.since, job.came) = (before.job.since, before.job.came);
                    }
                } else if let Some(place) = self.place_of(job, runs, boot) {
                    job.id = self.gone.remove(place).0.job.id;
                }
                self.names.insert(number, Known { job: job.clone(), runs, boot: boot.into() });
            }
        }
        self.known = self.names.values().cloned().collect();
    }

    /// Where among those that are gone the one stands that has come back as this job: the nearest by its arrival.
    fn place_of(&self, job: &Job, runs: bool, boot: &str) -> Option<usize> {
        let arrived = if runs { job.came } else { job.since }?;
        let gone = self.gone.iter().enumerate().filter(|(_, (one, _))| is_same(&one.job, job));
        let later = gone.filter_map(|(place, (one, _))| {
            let later = arrived - one.arrived()?;
            let most = if one.boot == boot { SAME_ARRIVAL } else { ARRIVAL_AFTER_A_START };
            (-SAME_ARRIVAL..=most).contains(&later).then_some((later.abs(), place))
        });
        later.min().map(|(_, place)| place)
    }

    /// The ends that are for good. A job that was cut off mostly begins again by itself, so its end is only told when it has not come
    /// back in time.
    fn ends(&mut self, hello: &Value, boot: &str, now: Seconds) -> Vec<Ended> {
        let mut before = std::mem::take(&mut self.ended);
        for entry in entries::<EndedEntry>(hello, "ended").take(MAX_JOBS) {
            let number = format!("{boot}-{}", entry.n);
            let known = self.names.get(&number).or(self.names_before.get(&number));
            let id = known.map_or(&number, |one| &one.job.id);
            let ended = before.remove(&number).unwrap_or_else(|| Some(self.end(id, &entry, now)));
            self.ended.insert(number, ended);
        }
        // The machine's list is short: one that waits here can have left it already.
        let waits = |ended: &Ended| may_begin_again(ended) && (0..=2 * COMES_BACK).contains(&(now - ended.at));
        self.ended.extend(before.into_iter().filter(|(_, ended)| ended.as_ref().is_some_and(waits)));
        for ended in self.ended.values_mut() {
            let is_back = |id: &str| self.known.iter().any(|one| one.job.id == id);
            *ended = ended.take().filter(|ended| !(may_begin_again(ended) && is_back(&ended.id)));
        }
        let is_sure = |ended: &&Ended| !may_begin_again(ended) || now - ended.at > COMES_BACK;
        self.ended.values().flatten().filter(is_sure).cloned().collect()
    }

    fn end(&self, id: &str, entry: &EndedEntry, now: Seconds) -> Ended {
        let (owner, title) = (text::clean(&entry.owner, DETAIL), text::clean(&entry.title, TITLE));
        let at = now - seconds(Some(entry.ago_s)).unwrap_or(0);
        let started = seconds(entry.ran_s).map(|ran| at - ran);
        let (result, lost) = match (&*entry.end, &*entry.why) {
            ("passed", _) => (Outcome::Passed, None),
            ("failed", _) => (Outcome::Failed, None),
            ("stopped", _) => (Outcome::Stopped, None),
            ("none", why) => (Outcome::NoResult, Some(lost(why))),
            _ => (Outcome::Unknown, None),
        };
        Ended {
            id: id.into(),
            project: self.project(&owner),
            work: Some(Work::of(&title)),
            title,
            detail: owner,
            at,
            result,
            lost,
            came: started.or(Some(at)).zip(seconds(entry.waited_s)).map(|(start, waited)| start - waited),
            started,
            ..Ended::default()
        }
    }
}

/// The entries of a list that have the agreed form.
fn entries<'a, T: Deserialize<'a>>(hello: &'a Value, name: &str) -> impl Iterator<Item = T> + use<'a, T> {
    let list = hello.get(name).and_then(Value::as_array).map_or(&[][..], Vec::as_slice);
    list.iter().filter_map(|entry| T::deserialize(entry).ok())
}

impl EndedEntry {
    fn may_begin_again(&self) -> bool {
        self.end == "none" && is_cut(lost(&self.why))
    }
}

fn may_begin_again(ended: &Ended) -> bool {
    ended.lost.is_some_and(is_cut)
}

/// Not its own fault: whoever sent it sends it again.
fn is_cut(lost: Lost) -> bool {
    matches!(lost, Lost::Memory | Lost::TakenBack)
}

fn is_same(a: &Job, b: &Job) -> bool {
    a.title == b.title && a.detail == b.detail
}

/// A length of time or an amount from outside, in whole numbers.
fn seconds(number: Option<f64>) -> Option<Seconds> {
    number.filter(|number| (0.0..=1e9).contains(number)).map(|number| number as Seconds)
}

fn lost(word: &str) -> Lost {
    match word {
        "memory" => Lost::Memory,
        "disk" => Lost::Disk,
        "time" => Lost::Time,
        "client" => Lost::Client,
        "packages" => Lost::Packages,
        "taken-back" => Lost::TakenBack,
        _ => Lost::Other,
    }
}

/// What the first of the waiting jobs waits for: a sentence for people whose beginning is agreed.
fn why(sentence: &str) -> Option<Why> {
    let known = [
        ("a place", Why::Place),
        ("processors", Why::Processors),
        ("memory", Why::Memory),
        ("the PC needs memory", Why::Memory),
        ("room on the", Why::Disk),
        ("the guest restarts", Why::Restart),
    ];
    known.iter().find(|(start, _)| sentence.starts_with(start)).map(|(_, why)| *why)
}

impl Source for Greeting {
    /// The commands stay here: one can hold a password, and `work` says what a person wants to know.
    fn read(&mut self, now: Seconds) -> Facts {
        let mut facts = self.look(now);
        let jobs = facts.running.iter_mut().chain(&mut facts.waiting).map(|job| &mut job.title);
        jobs.chain(facts.ended.iter_mut().map(|job| &mut job.title)).for_each(String::clear);
        facts
    }
}

impl Greeting {
    fn look(&mut self, now: Seconds) -> Facts {
        let Ok(frame) = greeting(self.machine.port, self.patience) else { return Facts::only(Answer::Off) };
        let Some(hello) = frame.and_then(|data| serde_json::from_slice::<Value>(&data).ok()) else {
            return Facts::only(Answer::Failed);
        };
        let boot = text::clean(hello.get("boot").and_then(Value::as_str).unwrap_or_default(), 40);
        let jobs = self.read_entries(&hello, &boot, now).or_else(|| self.read_lines(&hello, now));
        let Some((running, waiting)) = jobs else { return Facts::only(Answer::Failed) };
        let ended = self.ends(&hello, &boot, now);
        let number = |name: &str| hello.get(name).and_then(Value::as_f64).filter(|number| (0.0..=1e6).contains(number));
        let room = Room {
            places: number("slots").map(|places| places as usize),
            processors: number("for_new").or(number("processors")),
            memory_mb: number("memory_for_jobs_mb").map(|mb| mb as u64),
            why: hello.get("why").and_then(Value::as_str).and_then(why),
        };
        // The settings say whether its memory counts; its own number is newer than theirs.
        let Machine { project, memory_mb, .. } = &self.machine;
        let own = hello.get("memory_mb").and_then(Value::as_u64).filter(|mb| (1..=u64::from(MAX_MB)).contains(mb));
        let mb = memory_mb.map(|fixed| own.unwrap_or(fixed.into()));
        let holds = mb.into_iter().map(|mb| Share { project: project.clone(), mb }).collect();
        Facts { running, waiting, ended, holds, room: Some(room), ..Facts::only(Answer::On) }
    }
}

/// `owner: command, 12 s`, `owner: urgent (why): command, waiting 12 s`, `... waiting 12 s and 30 s of a pause`.
/// The owner holds no colon, the command may hold anything.
fn split(line: &str) -> Heard<'_> {
    let (owner, rest) = line.split_once(": ").unwrap_or(("", line));
    let before = |word: &str| rest.strip_prefix(word)?.strip_prefix(" (")?.split_once("): ");
    let (way, (reason, rest)) = match (before("urgent"), before("first")) {
        (Some(parts), _) => (Way::Urgent, parts),
        (None, Some(parts)) => (Way::First, parts),
        (None, None) => (Way::Ordinary, ("", rest)),
    };
    let age = rest.rsplit_once(", ").and_then(|(command, end)| {
        let end = end.strip_prefix("waiting ").unwrap_or(end);
        let (end, paused) = match end.split_once(" and ") {
            Some((end, pause)) => (end, whole(pause.strip_suffix(" of a pause")?)?),
            None => (end, 0),
        };
        Some((command, whole(end)?, paused))
    });
    match age {
        Some((command, age, paused)) => Heard { owner, way, reason, command, age: Some(age), paused },
        None => Heard { owner, way, reason, command: rest, age: None, paused: 0 },
    }
}

/// `12 s`
fn whole(text: &str) -> Option<Seconds> {
    text.strip_suffix(" s")?.parse::<u32>().ok().map(Seconds::from)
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
    use crate::source::work::Kind;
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
        let facts = machine.look(1000);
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
        let lines = r#"{"running":["blog-comments: t, 1 s","tree: t, 1 s","my-blog-x: urgent (users: cannot (all) log in): : shots t, 1 s","blog-"]}"#;
        let jobs = relay(vec![frame(lines)]).look(1000).running;
        assert_eq!(jobs.iter().map(|job| &*job.project).collect::<Vec<_>>(), ["blog", "shop", "shop", "shop"]);
        assert_eq!((&*jobs[2].title, &*jobs[2].detail), (": shots t", "my-blog-x"));
        assert_eq!((&*jobs[2].reason, &*jobs[0].reason), ("users: cannot (all) log in", ""));
        assert_eq!(jobs[2].work.as_ref().map(|work| work.kind), Some(Kind::Pictures));
    }

    #[test]
    fn the_machine_knows_its_memory_best() {
        for (said, counted) in
            [("9000", 9000), ("0", 5120), ("-1", 5120), ("\"9\"", 5120), ("1e30", 5120), ("null", 5120)]
        {
            let facts = relay(vec![frame(&format!(r#"{{"memory_mb":{said}}}"#))]).read(1000);
            assert_eq!(facts.holds, [Share { project: "shop".into(), mb: counted }], "{said}");
        }
        // Without a number in the settings it is left out: it may have a place in a queue, which counts it.
        let mut machine = relay(vec![frame(r#"{"memory_mb":9000}"#)]);
        machine.machine.memory_mb = None;
        assert!(machine.read(1000).holds.is_empty());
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
    fn a_job_is_followed_from_the_line_to_its_end() {
        let mut machine = relay(vec![
            frame(
                r#"{"running":["a: t, 90 s"],"queued":["a: t, waiting 40 s","b: first (merge (7) waits): u, waiting 5 s"]}"#,
            ),
            frame(r#"{"running":["a: t, 4 s"],"queued":["b: first (merge (7) waits): u, waiting 15 s"]}"#),
            frame(
                r#"{"running":[],"queued":["b: first (merge (7) waits): u, waiting 25 s","a: t, waiting 60 s","a: t, waiting 1 s"]}"#,
            ),
        ]);
        let first = machine.look(1000);
        let (ran, waits) = (&first.running[0], &first.waiting[0]);
        assert_ne!(ran.id, waits.id);
        assert_eq!((first.waiting[1].way, &*first.waiting[1].title), (Way::First, "u"));
        assert_eq!(&*first.waiting[1].reason, "merge (7) waits");
        // It got its turn: the same number, and it still knows when it came.
        let second = machine.read(1010);
        assert_eq!((&second.running[0].id, second.running[0].came), (&waits.id, Some(960)));
        assert_eq!(second.waiting[0].id, first.waiting[1].id);
        // It has to begin again, so its waiting time goes back to before its start; the last one is new.
        let third = machine.read(1020).waiting;
        assert_eq!((&third[1].id, third[1].since), (&waits.id, Some(960)));
        assert!(![&ran.id, &waits.id].contains(&&third[2].id));
    }

    #[test]
    fn a_missed_answer_changes_no_job() {
        let off = Vec::new;
        let mut machine = relay(vec![
            frame(r#"{"running":["a: t, 90 s","a: u, 20 s"],"queued":["b: v, waiting 40 s"]}"#),
            off(),
            frame(r#"{"running":["a: t, 110 s","a: u, 40 s","b: v, 5 s"]}"#),
            off(),
            frame(r#"{"running":["a: t, 400 s"]}"#),
        ]);
        let first = machine.read(1000);
        assert_eq!(machine.read(1010).answer, Answer::Off);
        let jobs = machine.read(1020).running;
        let ids = |jobs: &[Job]| jobs.iter().map(|job| job.id.clone()).collect::<Vec<_>>();
        assert_eq!(ids(&jobs), ids(&[first.running, first.waiting].concat()));
        assert_eq!(jobs[2].came, Some(960));
        // After a long silence nobody can tell.
        machine.read(1030);
        assert!(!ids(&jobs).contains(&machine.read(1300).running[0].id));
    }

    #[test]
    fn a_machine_that_starts_anew_gives_its_jobs_more_time() {
        let waits = |boot: &str, waited: &[i64]| {
            let one = |(n, waited): (usize, &i64)| {
                format!(r#"{{"n":{n},"owner":"a","title":"t","state":"waiting","age_s":{waited}}}"#)
            };
            let jobs: Vec<_> = waited.iter().enumerate().map(one).collect();
            frame(&format!(r#"{{"boot":"{boot}","jobs":[{}]}}"#, jobs.join(",")))
        };
        // The second try says 40 s less than have gone by.
        for (boot, late, is_known) in
            [("x", 40, true), ("x", 90, true), ("x", 91, false), ("k", 20, true), ("k", 40, false)]
        {
            let empty = frame(&format!(r#"{{"boot":"{boot}","jobs":[]}}"#));
            let again = waits(boot, &[160 - late]);
            let again = String::from_utf8_lossy(&again[5..]).replace(r#""n":0"#, r#""n":7"#);
            let mut machine = relay(vec![waits("k", &[100]), Vec::new(), empty, frame(&again)]);
            let first = machine.read(1000).waiting[0].id.clone();
            machine.read(1010);
            machine.read(1050);
            assert_eq!(machine.read(1060).waiting[0].id == first, is_known, "{boot} {late}");
        }
        // Of two with the same words each finds itself, by the nearest arrival.
        let mut machine = relay(vec![waits("k", &[100, 40]), waits("x", &[75, 135])]);
        let ids = |jobs: Vec<Job>| jobs.into_iter().map(|job| job.id).collect::<Vec<_>>();
        assert_eq!(ids(machine.read(1000).waiting), ["k-0", "k-1"]);
        assert_eq!(ids(machine.read(1040).waiting), ["k-1", "k-0"]);
    }

    #[test]
    fn no_command_leaves_the_reader() {
        let lines = r#"{"running":["a: API_KEY=\"hunter2\" ./deploy, 1 s"],"queued":["a: urgent (it broke): tool hunter2, waiting 1 s"]}"#;
        let jobs = r#"{"jobs":[{"n":1,"title":"tool hunter2","state":"running","age_s":1}],"ended":[{"n":2,"title":"tool hunter2","ago_s":1,"end":"passed"}]}"#;
        for text in [lines, jobs] {
            let facts = relay(vec![frame(text)]).read(1000);
            assert_eq!(facts.running.len(), 1);
            assert!(!format!("{facts:?}").contains("hunter2"), "{facts:?}");
        }
    }

    #[test]
    fn time_in_a_pause_is_told_apart() {
        let lines = r#"{"queued":["a: t, waiting 40 s and 300 s of a pause","a: x and 3 s of a pause"],
            "why":"processors: it needs 1.5","slots":8,"for_new":3.0,"processors":9}"#;
        let facts = relay(vec![frame(lines)]).look(1000);
        assert_eq!((facts.waiting[0].since, facts.waiting[0].paused), (Some(660), 300));
        assert_eq!((&*facts.waiting[1].title, facts.waiting[1].since), ("x and 3 s of a pause", None));
        let room = Room { places: Some(8), processors: Some(3.0), memory_mb: None, why: Some(Why::Processors) };
        assert_eq!(facts.room, Some(room));
        assert_eq!((why("the guest restarts first, for more"), why("something new")), (Some(Why::Restart), None));
    }

    #[test]
    fn a_machine_that_says_more() {
        let mut machine = relay(vec![
            frame(
                r#"{"boot":"k","running":["a: t, 1 s"],"jobs":[
                {"n":4,"owner":"blog-x","title":"npm test","state":"running","age_s":9.4,"waited_s":15,"pause_s":5,"usual_s":70,"mb":800,"processors":1.4,"way":"","reason":""},
                {"n":5,"owner":"tree","title":"u","state":"waiting","age_s":3,"pause_s":40,"usual_s":null,"mb":700,"processors":1,"way":"first","reason":"merge"},
                {"n":"x"},7],
                "ended":[{"n":2,"owner":"tree","title":"cargo test","waited_s":30,"ran_s":100,"ago_s":50,"end":"passed","why":""},
                {"n":3,"owner":"tree","ran_s":5,"ago_s":1,"end":"none","why":"taken-back"},{"n":1,"ago_s":2,"end":"odd"}]}"#,
            ),
            frame(r#"{"boot":"k","jobs":[],"ended":[{"n":2,"owner":"tree","ran_s":100,"ago_s":61,"end":"passed"}]}"#),
            frame(r#"{"boot":"k","jobs":[],"ended":[]}"#),
        ]);
        let facts = machine.read(1000);
        let (run, wait) = (&facts.running[0], &facts.waiting[0]);
        assert_eq!((&*run.id, &*run.project, run.since, run.came), ("k-4", "blog", Some(991), Some(971)));
        assert_eq!((run.expected, run.mb, run.processors), (Some(70), Some(800), Some(1.4)));
        assert_eq!((&*wait.id, wait.way, &*wait.reason, wait.expected), ("k-5", Way::First, "merge", None));
        // It came before the pause, which its age leaves out.
        assert_eq!((wait.since, wait.paused, run.paused), (Some(957), 40, 5));
        let ends: Vec<_> = facts.ended.iter().map(|end| (&*end.id, end.result, end.lost, end.at)).collect();
        let expected = [("k-1", Outcome::Unknown, None, 998), ("k-2", Outcome::Passed, None, 950)];
        assert_eq!(ends, expected);
        assert_eq!((facts.ended[1].started, facts.ended[1].came), (Some(850), Some(820)));
        // The end stays as it was understood first, though its age wanders.
        assert_eq!(machine.read(1012).ended, [facts.ended[1].clone()]);
        // The PC took back the room of the third one, and it has not come again.
        let ends = machine.read(1125).ended;
        let ends: Vec<_> = ends.iter().map(|end| (&*end.id, end.result, end.lost, end.at)).collect();
        assert_eq!(ends, [("k-3", Outcome::NoResult, Some(Lost::TakenBack), 999)]);
    }

    #[test]
    fn hostile_texts() {
        let line = format!("a\\u0000\\u202e: <img src=x onerror=alert(1)>\\r\\n{}, 5 s", "x".repeat(3000));
        let mut machine = relay(vec![frame(&format!(r#"{{"running":["{line}","no form at all","",7]}}"#))]);
        let jobs = machine.look(1000).running;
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
