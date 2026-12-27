use queue_core::Seconds;
use queue_core::source::status::StatusFolder;
use queue_core::source::{Answer, DETAIL, Facts, MAX_JOBS, Outcome, Source, TITLE};
use queue_core::utc;
use std::fs::{self, File};
use std::path::PathBuf;
use std::time::{Duration, UNIX_EPOCH};

mod common;
use common::Folder;

const NOW: Seconds = 1_798_000_000; // 2026-12-23T04:26:40Z

fn job(state: &str) -> String {
    format!(
        r#"{{"protocol":1,"project":"Shop","title":"All tests","detail":"PR 7","state":"{state}","since":"2026-12-23T04:20:00Z",
        "ended":null,"memory_mb":2048,"expected_s":300}}"#
    )
}

/// `age`: seconds since the file was touched.
fn put(folder: &Folder, name: &str, text: impl AsRef<[u8]>, age: Seconds) -> PathBuf {
    let path = folder.0.join(name);
    fs::write(&path, text).unwrap();
    let time = UNIX_EPOCH + Duration::from_secs((NOW - age) as u64);
    File::options().write(true).open(&path).unwrap().set_modified(time).unwrap();
    path
}

fn read(folder: &Folder) -> Facts {
    StatusFolder::new(folder.0.clone()).read(NOW)
}

#[test]
fn the_example_of_the_page_is_read() {
    let page = include_str!("../../docs/status-files.md");
    let example = page.split("```json\n").nth(1).unwrap().split("```").next().unwrap();
    let folder = Folder::new("status-page");
    put(&folder, "x.json", example, 0);
    let facts = read(&folder);
    assert_eq!((facts.running.len(), facts.unread), (1, 0));
    assert!(facts.running[0].expected.is_some() && facts.holds.len() == 1);
}

#[test]
fn every_state() {
    let folder = Folder::new("status-states");
    for state in ["waiting", "running", "passed", "failed", "stopped"] {
        put(&folder, &format!("{state}.json"), job(state), 10);
    }
    let facts = read(&folder);
    assert_eq!((facts.answer, facts.unread), (Answer::On, 0));
    let run = &facts.running[0];
    assert_eq!((&*run.id, &*run.project, &*run.title, &*run.detail), ("running", "shop", "All tests", "PR 7"));
    assert_eq!((run.since, run.expected, run.limit), (Some(NOW - 400), Some(300), None));
    assert_eq!(facts.waiting.len(), 1);
    // Only what runs holds memory.
    assert_eq!(facts.holds.iter().map(|share| share.mb).collect::<Vec<_>>(), [2048]);
    let mut results: Vec<_> = facts.ended.iter().map(|job| (&*job.id, job.result, job.at)).collect();
    results.sort_by_key(|(id, ..)| *id);
    // Without a time of its end the last change of the file counts.
    let at = NOW - 10;
    assert_eq!(
        results,
        [("failed", Outcome::Failed, at), ("passed", Outcome::Passed, at), ("stopped", Outcome::Stopped, at)]
    );
}

#[test]
fn a_job_nobody_touches_is_lost_and_can_come_back() {
    let folder = Folder::new("status-lost");
    let mut source = StatusFolder::new(folder.0.clone());
    put(&folder, "a.json", job("running"), 90);
    assert_eq!(source.read(NOW).running.len(), 1);
    put(&folder, "a.json", job("running"), 91);
    put(&folder, "b.json", job("waiting"), 5000);
    let facts = source.read(NOW);
    assert!(facts.running.is_empty() && facts.waiting.is_empty() && facts.holds.is_empty());
    assert!(facts.ended.iter().all(|job| job.result == Outcome::Lost) && facts.ended.len() == 2);
    put(&folder, "a.json", job("running"), 0);
    assert_eq!(source.read(NOW).running.len(), 1);
}

#[test]
fn ended_jobs_leave_after_a_day() {
    let folder = Folder::new("status-day");
    put(&folder, "old.json", job("passed"), 86_400);
    put(&folder, "new.json", job("passed"), 86_399);
    put(&folder, "lost.json", job("running"), 86_400);
    let ended = |time: Seconds| {
        job("passed").replace("\"ended\":null", &format!("\"ended\":\"{}\"", utc::format(time).unwrap()))
    };
    put(&folder, "told.json", ended(NOW - 86_400), 0);
    put(&folder, "future.json", ended(NOW + 5000), 0);
    let facts = read(&folder);
    assert_eq!(
        facts.ended.iter().map(|job| (&*job.id, job.at)).collect::<Vec<_>>(),
        [("future", NOW), ("new", NOW - 86_399)]
    );
}

#[test]
fn a_half_written_file_keeps_what_was_known() {
    let folder = Folder::new("status-half");
    let mut source = StatusFolder::new(folder.0.clone());
    let whole = job("running");
    put(&folder, "a.json", &whole, 0);
    let before = source.read(NOW).running;
    for length in 0..whole.len() {
        put(&folder, "a.json", &whole[..length], 0);
        let facts = source.read(NOW);
        assert_eq!((facts.running, facts.unread), (before.clone(), 0), "{length}");
    }
    // Broken from the start: nothing to show, but it is counted.
    let facts = read(&folder);
    assert_eq!((facts.running.len(), facts.unread, facts.answer), (0, 1, Answer::On));
    // Broken for long: lost like any other.
    put(&folder, "a.json", "{", 200);
    assert_eq!(source.read(NOW).ended[0].result, Outcome::Lost);
    // Gone for a moment, as when a script removes and moves: known no more, and no error.
    fs::remove_file(folder.0.join("a.json")).unwrap();
    assert_eq!(source.read(NOW), Facts::only(Answer::On));
}

#[test]
fn broken_and_hostile_contents() {
    let folder = Folder::new("status-hostile");
    let good = job("running");
    let bad: Vec<Vec<u8>> = vec![
        b"".into(),
        b"null".into(),
        b"[]".into(),
        b"\"text\"".into(),
        vec![0; 4096],
        vec![0xff, 0xfe, b'{', 0, b'}', 0],
        "[".repeat(16_000).into(),
        format!("{good}{good}").into(),
        good.replace("\"protocol\":1", "\"protocol\":2").into(),
        good.replace("\"protocol\":1", "\"protocol\":\"1\"").into(),
        good.replace("\"Shop\"", "7").into(),
        good.replace("\"Shop\"", "\"\\u0000\\u202e \"").into(),
        good.replace("\"All tests\"", "\"\"").into(),
        good.replace("\"running\"", "\"exploded\"").into(),
        good.replace("2026-12-23T04:20:00Z", "yesterday").into(),
        good.replace("2026-12-23T04:20:00Z", "2026-12-23T04:20:00+03:00").into(),
        good.replace("PR 7", &"x".repeat(20_000)).into(),
    ];
    for (number, text) in bad.iter().enumerate() {
        put(&folder, &format!("bad-{number}.json"), text, 0);
    }
    let facts = read(&folder);
    assert_eq!((facts.unread, facts.running.len(), facts.waiting.len(), facts.ended.len()), (bad.len(), 0, 0, 0));
}

#[test]
fn texts_are_cleaned_and_wrong_extras_ignored() {
    let folder = Folder::new("status-texts");
    let text = format!(
        "\u{feff}{{\"protocol\":1,\"project\":\"__proto__\",\"title\":\"<script>alert(1)</script>\\r\\n\\u202e{}\",\"detail\":[1],
        \"state\":\"running\",\"since\":\"2030-01-01T00:00:00Z\",\"memory_mb\":-5,\"expected_s\":1e99,\"command\":\"calc.exe\"}}",
        "y".repeat(500)
    );
    put(&folder, "a.json", text, 0);
    put(&folder, "b.json", job("running").replace("PR 7", &"d".repeat(500)).replace("2048", "4294967295"), 0);
    let facts = read(&folder);
    let (a, b) = (
        facts.running.iter().find(|job| job.id == "a").unwrap(),
        facts.running.iter().find(|job| job.id == "b").unwrap(),
    );
    assert_eq!(a.project, "__proto__");
    assert!(a.title.starts_with("<script>alert(1)</script> yyy") && a.title.chars().count() == TITLE);
    assert_eq!((&*a.detail, a.expected, a.since), ("", None, Some(NOW))); // a start in the future is now
    assert_eq!(b.detail.chars().count(), DETAIL);
    assert!(facts.holds.is_empty());
}

#[test]
fn only_plain_files_with_plain_names() {
    let folder = Folder::new("status-names");
    let long = format!("{}.json", "n".repeat(101));
    for name in ["a.json.new", "a.txt", ".hidden.json", ".json", "json", "sp ace.json", "a;b.json", "ы.json", &long] {
        put(&folder, name, job("running"), 0);
    }
    fs::create_dir(folder.0.join("folder.json")).unwrap();
    #[cfg(unix)]
    std::os::unix::fs::symlink(folder.0.join("a.txt"), folder.0.join("link.json")).unwrap();
    assert_eq!(read(&folder), Facts::only(Answer::On));
}

#[test]
fn a_crowd_is_cut() {
    let folder = Folder::new("status-crowd");
    for number in 0..1100 {
        put(&folder, &format!("{number}.json"), job("running"), 0);
    }
    assert_eq!(read(&folder).running.len(), MAX_JOBS);
}

#[test]
fn no_folder() {
    let folder = Folder::new("status-none");
    assert_eq!(StatusFolder::new(folder.0.join("none")).read(NOW), Facts::only(Answer::Failed));
    let file = put(&folder, "file", "", 0);
    assert_eq!(StatusFolder::new(file).read(NOW), Facts::only(Answer::Failed));
}
