use queue_core::board::Icon;
use queue_core::desk::{Desk, Watcher, clean_up, set_up};
use queue_core::source::Answer;
use queue_core::source::made_up::Scene;
use serde_json::json;
use std::fs;
use std::path::Path;
use std::time::Instant;

mod common;
use common::Folder;

const NOW: i64 = 1_798_000_000;

/// Its history lies beside the settings.
fn watcher(file: &Path) -> Watcher {
    Watcher::new(file.into(), file.with_file_name("history"))
}

fn job() -> &'static str {
    r#"{"protocol":1,"project":"shop","title":"All tests","state":"running","since":"2026-12-23T04:20:00Z"}"#
}

#[test]
fn the_first_start_leads_to_a_folder_that_works() {
    let folder = Folder::new("desk-first");
    let file = folder.0.join("own").join("settings.json");
    let mut watcher = watcher(&file);
    let look = watcher.look(NOW);
    assert!(look.picture.sources.is_empty() && look.settings.problems.is_empty() && !look.picture.can_pause);
    assert!(look.picture.memory.is_some());

    set_up(&file).unwrap();
    let now = queue_core::now();
    fs::write(file.with_file_name("status").join("a.json"), job()).unwrap();
    let picture = watcher.look(now).picture; // the same watcher: no new start needed
    assert_eq!((picture.sources[0].answer, picture.sources[0].kind), (Answer::On, "status"));
    assert_eq!(picture.running.len(), 1);

    // A second time changes nothing.
    fs::write(&file, "{}").unwrap();
    assert!(set_up(&file).is_err());
    assert_eq!(fs::read_to_string(&file).unwrap(), "{}");
}

#[test]
fn the_switch() {
    let folder = Folder::new("desk-switch");
    let (file, pause) = (folder.0.join("settings.json"), folder.0.join("pause.json"));
    let write = |readers: bool| {
        fs::write(&file, json!({"pause_file": pause, "pause_readers_installed": readers}).to_string()).unwrap()
    };
    let mut watcher = watcher(&file);
    let mut desk = Desk::new();

    write(false);
    desk.take(watcher.look(NOW), NOW);
    assert!(!desk.picture.can_pause);
    assert!(desk.pause(60, NOW).is_err() && desk.resume(NOW).is_err());
    assert!(!pause.exists());

    write(true);
    desk.take(watcher.look(NOW), NOW);
    assert!(desk.pause(61, NOW).is_err());
    assert!(!pause.exists());
    desk.pause(60, NOW).unwrap();
    assert_eq!(desk.picture.icon, Icon::Paused);
    assert!(pause.exists());
    // Whoever writes the file, the picture follows it.
    desk.take(watcher.look(NOW), NOW + 3600);
    assert_eq!(desk.picture.pause, None);
    desk.take(watcher.look(NOW), NOW + 1);
    assert!(desk.picture.pause.is_some());

    // A look that began before the PC was given back does not bring the pause back.
    let late = watcher.look(NOW);
    desk.resume(NOW + 2).unwrap();
    desk.take(late, NOW + 3);
    assert_eq!((desk.picture.pause.clone(), pause.exists()), (None, false));

    desk.pause(720, NOW).unwrap();
    clean_up(&file).unwrap();
    assert!(!pause.exists());
    clean_up(&file).unwrap();
    clean_up(&folder.0.join("none.json")).unwrap();
}

#[test]
fn clean_up_leaves_a_foreign_pause() {
    let folder = Folder::new("desk-foreign");
    let (file, pause) = (folder.0.join("settings.json"), folder.0.join("pause.json"));
    fs::write(&file, json!({"pause_file": pause, "pause_readers_installed": false}).to_string()).unwrap();
    fs::write(&pause, "somebody's").unwrap();
    clean_up(&file).unwrap();
    assert!(pause.exists());
}

#[test]
fn slow_sources_are_asked_side_by_side() {
    let listeners: Vec<_> = (0..4).map(|_| std::net::TcpListener::bind("127.0.0.1:0").unwrap()).collect();
    let folder = Folder::new("desk-slow");
    let file = folder.0.join("settings.json");
    let sources: Vec<_> =
        listeners.iter().map(|one| json!({"kind": "greeting", "port": one.local_addr().unwrap().port()})).collect();
    fs::write(&file, json!({"sources": sources}).to_string()).unwrap();
    let clock = Instant::now();
    let picture = watcher(&file).look(NOW).picture;
    assert!(picture.sources.len() == 4 && picture.sources.iter().all(|source| source.answer == Answer::Off));
    assert!(clock.elapsed().as_secs() < 6);
}

#[test]
fn every_scene_of_the_demo() {
    for (scene, name) in Scene::ALL {
        let mut desk = Desk::demo(scene, NOW);
        desk.take(Watcher::demo(scene, NOW).look(NOW), NOW);
        let expected = match scene {
            Scene::Paused | Scene::Finishing => Icon::Paused,
            Scene::Running | Scene::Crowded => Icon::Running,
            _ => Icon::Idle,
        };
        assert_eq!(desk.picture.icon, expected, "{name}");
        assert_eq!(Scene::named(name), Some(scene));
        if desk.picture.can_pause {
            desk.pause(720, NOW).unwrap();
            assert_eq!(desk.picture.icon, Icon::Paused);
            desk.resume(NOW).unwrap();
            assert_ne!(desk.picture.icon, Icon::Paused);
        }
    }
}
