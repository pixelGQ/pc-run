use queue_core::Seconds;
use queue_core::source::queue::{Holder, QueueFolder, Seen, facts};
use queue_core::source::{Answer, Facts, Job, MAX_JOBS, Source};
use std::fs::{self, File};
use std::time::{Duration, UNIX_EPOCH};

mod common;
use common::Folder;

const NOW: Seconds = 1_798_000_000;
const MACHINE: &str = "8f0f7f3c-1111-2222-3333-0123456789ab";

fn job(number: u32) -> String {
    format!("{number:032x}")
}

/// A file made and written so many seconds ago.
fn seen(name: String, created: Seconds, written: Seconds) -> Seen {
    Seen { name, created: NOW - created, written: NOW - written, holder: Holder::Job }
}

fn ticket(number: u64, project: &str, id: u32, created: Seconds, written: Seconds) -> Seen {
    seen(format!("wait.{number:010}.{project}.5120.8.0.{}.-", job(id)), created, written)
}

fn run(project: &str, id: u32, created: Seconds, holder: Holder) -> Seen {
    Seen { holder, ..seen(format!("run.{project}.5120.8.7.{}.nightly", job(id)), created, created) }
}

fn served(project: &str, number: u64) -> Seen {
    seen(format!("served.{project}.{number:010}"), 0, 0)
}

fn ids(jobs: &[Job]) -> Vec<u32> {
    jobs.iter().map(|job| u32::from_str_radix(&job.id, 16).unwrap()).collect()
}

#[test]
fn who_runs_since_when_and_for_how_long() {
    let facts = facts(&[run("shop", 2, 60, Holder::Job), run("blog", 1, 400, Holder::Job)], NOW);
    assert_eq!((facts.answer, ids(&facts.running)), (Answer::On, vec![1, 2]));
    let first = &facts.running[0];
    assert_eq!((&*first.project, &*first.detail, &*first.title), ("blog", "nightly", ""));
    assert_eq!((first.since, first.limit, first.expected), (Some(NOW - 400), Some(420), None));
    assert_eq!(facts.holds.iter().map(|share| share.mb).collect::<Vec<_>>(), [5120, 5120]);
}

#[test]
fn a_dead_job_counts_while_its_machine_may_be_on() {
    let states = |age| {
        let all = [
            run("shop", 1, age, Holder::Job),
            run("shop", 2, age, Holder::Machine),
            run("shop", 3, age, Holder::Nobody),
        ];
        let facts = facts(&all, NOW);
        assert_eq!(facts.holds.len(), facts.running.len());
        ids(&facts.running)
    };
    assert_eq!(states(419), [1, 2]);
    assert_eq!(states(420), [1]); // one that lives and is over its time is still there
}

#[test]
fn the_order_is_that_of_the_queue() {
    let files = [
        ticket(14, "shop", 14, 10, 0),
        ticket(11, "shop", 11, 90, 0),
        ticket(15, "maps", 15, 5, 0),
        ticket(12, "blog", 12, 900, 0), // the oldest by the clock, which does not count
        served("shop", 9),
        served("shop", 3), // a leftover: the highest counts
        served("blog", 10),
        served("maps", 9_999_999_999), // nobody's, so maps never started
    ];
    let facts = facts(&files, NOW);
    assert_eq!(ids(&facts.waiting), [15, 11, 14, 12]);
    assert_eq!(facts.waiting[3].since, Some(NOW - 900));
    assert!(facts.running.is_empty() && facts.holds.is_empty() && facts.unread == 0);
}

#[test]
fn a_ticket_without_questions_is_skipped() {
    let files = [
        ticket(1, "shop", 1, 500, 59),
        ticket(2, "shop", 2, 500, 60),
        ticket(3, "shop", 3, 500, 5000),
        ticket(4, "shop", 4, 0, -59), // the clock was set back a little
        ticket(5, "shop", 5, 0, -60),
    ];
    let facts = facts(&files, NOW);
    assert_eq!(ids(&facts.waiting), [1, 4]);
    assert!(facts.waiting.iter().all(|job| job.since <= Some(NOW)));
}

#[test]
fn one_job_is_never_shown_twice() {
    let facts = facts(&[ticket(1, "shop", 1, 9, 0), ticket(2, "shop", 2, 9, 0), run("shop", 1, 0, Holder::Job)], NOW);
    assert_eq!((ids(&facts.running), ids(&facts.waiting)), (vec![1], vec![2]));
}

#[test]
fn a_crowd_is_cut_at_its_end() {
    let files: Vec<_> = (0..300).rev().map(|number| ticket(number.into(), "shop", number, 9, 0)).collect();
    let facts = facts(&files, NOW);
    assert_eq!(ids(&facts.waiting), (0..MAX_JOBS as u32).collect::<Vec<_>>());
}

#[test]
fn a_real_folder() {
    let folder = Folder::new("queue-real");
    let now = queue_core::now();
    let put = |name: String, text: &str, age: u64| {
        let path = folder.0.join(name);
        fs::write(&path, text).unwrap();
        let time = UNIX_EPOCH + Duration::from_secs(now as u64 - age);
        File::options().write(true).open(&path).unwrap().set_modified(time).unwrap();
    };
    let mut source = QueueFolder::new(folder.0.clone());
    assert_eq!(source.read(now), Facts::only(Answer::On));

    for own in ["end", "gate", "start", "together", "memory-wanted", "readme.txt"] {
        put(own.into(), "5120", 0);
    }
    put(ticket(7, "shop", 7, 0, 0).name, "", 0);
    put(ticket(6, "shop", 6, 0, 0).name, "", 100);
    put(run("shop", 1, 0, Holder::Job).name, MACHINE, 0);
    put(run("shop", 2, 0, Holder::Job).name, "", 0);
    put(run("shop", 3, 0, Holder::Job).name, &MACHINE[..20], 0); // half-written by a job that died
    fs::create_dir(folder.0.join(run("shop", 4, 0, Holder::Job).name)).unwrap();
    #[cfg(unix)]
    std::os::unix::fs::symlink("nowhere", folder.0.join(run("shop", 5, 0, Holder::Job).name)).unwrap();
    let before = folder.names();
    let facts = source.read(now);
    assert_eq!((ids(&facts.running), ids(&facts.waiting)), (vec![1], vec![7]));
    assert!(facts.running[0].since.is_some_and(|since| (now - since).abs() <= 5));
    assert_eq!(folder.names(), before);

    assert_eq!(QueueFolder::new(folder.0.join("none")).read(now), Facts::only(Answer::Failed));
}

/// Files come and go while the folder is read: every answer is whole, and none is a failure.
#[test]
fn files_that_vanish_meanwhile() {
    let folder = Folder::new("queue-vanish");
    let path = |id| folder.0.join(run("shop", id, 0, Holder::Job).name);
    std::thread::scope(|scope| {
        let writer = scope.spawn(|| {
            for round in 0..300 {
                let id = round % 7;
                fs::write(path(id), MACHINE).unwrap();
                let _ = fs::remove_file(path((id + 4) % 7));
            }
        });
        let mut source = QueueFolder::new(folder.0.clone());
        while !writer.is_finished() {
            let facts = source.read(queue_core::now());
            assert_eq!(facts.answer, Answer::On);
            assert!(facts.running.len() <= 7);
        }
    });
}

/// As the queue does it: the job keeps its file open and shares it with nobody.
#[cfg(windows)]
#[test]
fn a_held_file_lives() {
    use std::os::windows::fs::OpenOptionsExt;
    let folder = Folder::new("queue-held");
    let path = folder.0.join(run("shop", 1, 0, Holder::Job).name);
    let mut source = QueueFolder::new(folder.0.clone());
    let held = File::options().write(true).create_new(true).share_mode(0).open(&path).unwrap();
    assert_eq!(source.read(queue_core::now()).running.len(), 1);
    drop(held);
    assert!(source.read(queue_core::now()).running.is_empty());
}
