use queue_core::pause::{Pause, PauseStore};
use std::fs;

mod common;
use common::Folder;

const T: i64 = 1_798_000_000; // 2026-12-23T04:26:40Z

#[test]
fn written_whole_in_the_agreed_form() {
    let folder = Folder::new("form");
    let mut store = PauseStore::File(folder.0.join("pause.json"));
    store.write(&Pause::new(T, Some(60), false)).unwrap();
    assert_eq!(
        fs::read_to_string(folder.0.join("pause.json")).unwrap(),
        r#"{"protocol":1,"since":"2026-12-23T04:26:40Z","until":"2026-12-23T05:26:40Z","stop":false}"#
    );
    assert_eq!(folder.names(), ["pause.json"]);
    // The next one takes its place.
    store.write(&Pause::new(T, None, true)).unwrap();
    assert_eq!(store.read(T + 1_000), Some(Pause { since: T, until: None, stop: true }));
    assert_eq!(folder.names(), ["pause.json"]);
}

#[test]
fn ends_with_its_time() {
    let folder = Folder::new("time");
    let mut store = PauseStore::File(folder.0.join("pause.json"));
    store.write(&Pause::new(T, Some(30), false)).unwrap();
    assert!(store.read(T + 1799).is_some());
    assert!(store.read(T + 1800).is_none());
}

#[test]
fn a_broken_file_is_no_pause() {
    let folder = Folder::new("broken");
    let store = PauseStore::File(folder.0.join("pause.json"));
    let since = r#""since":"2026-12-23T04:26:40Z""#;
    for text in [
        String::new(),
        "{".into(),
        "[]".into(),
        "null".into(),
        format!(r#"{{"protocol":1,{since},"stop":false}}"#),
        format!(r#"{{"protocol":2,{since},"until":null,"stop":false}}"#),
        format!(r#"{{"protocol":1,{since},"until":"later","stop":false}}"#),
        format!(r#"{{"protocol":1,{since},"until":"2026-12-23T08:26:40+03:00","stop":false}}"#),
        format!(r#"{{"protocol":1,{since},"until":"2026-12-23T04:26:39Z","stop":false}}"#),
        format!(r#"{{"protocol":1,{since},"until":null,"stop":false,"more":"{}"}}"#, "x".repeat(5000)),
    ] {
        fs::write(folder.0.join("pause.json"), &text).unwrap();
        assert_eq!(store.read(T), None, "{text}");
    }
    fs::write(folder.0.join("pause.json"), [0xff, 0xfe, 0x00]).unwrap();
    assert_eq!(store.read(T), None);
    fs::write(folder.0.join("pause.json"), format!(r#"{{"protocol":1,{since},"until":null,"stop":false,"more":1}}"#))
        .unwrap();
    assert!(store.read(T).is_some());
}

#[test]
fn one_written_by_hand_counts_as_for_those_who_start_tests() {
    let folder = Folder::new("hand");
    let store = PauseStore::File(folder.0.join("pause.json"));
    let since = r#""protocol":1,"since":"2026-12-23T04:26:40Z""#;
    for (text, until) in [
        (format!("{{{since},\"until\":\"2026-12-23T05:26:40Z\"}}"), T + 3600),
        (format!("\u{feff}{{{since},\"until\":\"2026-12-23T05:26:40Z\",\"stop\":false}}"), T + 3600),
        // Nobody waits for more than twelve hours.
        (format!("{{{since},\"until\":null}}"), T + 12 * 3600),
        (format!("{{{since},\"until\":\"2026-12-30T04:26:40Z\"}}"), T + 12 * 3600),
    ] {
        fs::write(folder.0.join("pause.json"), &text).unwrap();
        assert!(store.read(until - 1).is_some_and(|pause| !pause.stop) && store.read(until).is_none(), "{text}");
    }
}

#[test]
fn removing_is_safe() {
    let folder = Folder::new("remove");
    let mut store = PauseStore::File(folder.0.join("pause.json"));
    store.remove().unwrap(); // nothing there
    fs::write(folder.0.join("pause.json"), "broken").unwrap();
    store.remove().unwrap();
    assert!(folder.names().is_empty());
}

#[test]
fn something_else_in_its_place_is_left_alone() {
    let folder = Folder::new("other");
    fs::create_dir(folder.0.join("pause.json")).unwrap();
    fs::write(folder.0.join("pause.json").join("keep"), "").unwrap();
    let mut store = PauseStore::File(folder.0.join("pause.json"));
    assert_eq!(store.read(T), None);
    assert!(store.write(&Pause::new(T, None, false)).is_err());
    assert!(store.remove().is_err());
    assert!(folder.0.join("pause.json").join("keep").exists());
    assert_eq!(folder.names(), ["pause.json"]);
}

#[test]
fn a_missing_folder_is_an_error_and_not_created() {
    let folder = Folder::new("missing");
    let path = folder.0.join("no-such-folder").join("pause.json");
    assert!(PauseStore::File(path).write(&Pause::new(T, None, false)).is_err());
    assert!(folder.names().is_empty());
}

#[cfg(unix)]
#[test]
fn a_link_is_not_followed() {
    let folder = Folder::new("link");
    let target = folder.0.join("target");
    fs::write(&target, "mine").unwrap();
    std::os::unix::fs::symlink(&target, folder.0.join("pause.json")).unwrap();
    let mut store = PauseStore::File(folder.0.join("pause.json"));
    assert!(store.write(&Pause::new(T, None, false)).is_err());
    assert!(store.remove().is_err());
    assert_eq!(fs::read_to_string(target).unwrap(), "mine");
}
