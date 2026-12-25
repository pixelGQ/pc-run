use queue_core::board::Icon;
use queue_core::desk::{Desk, Watcher, clean_up, set_up};
use queue_core::language::LanguageStore;
use queue_core::settings::{Language, Settings};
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

    set_up(&file, Language::Russian).unwrap();
    assert_eq!(watcher.look(NOW).settings.language, Language::Russian);
    let now = queue_core::now();
    fs::write(file.with_file_name("status").join("a.json"), job()).unwrap();
    let picture = watcher.look(now).picture; // the same watcher: no new start needed
    assert_eq!((picture.sources[0].answer, picture.sources[0].kind), (Answer::On, "status"));
    assert_eq!(picture.running.len(), 1);

    // A second time changes nothing.
    fs::write(&file, "{}").unwrap();
    assert!(set_up(&file, Language::Auto).is_err());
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
    let mut desk = Desk::new(LanguageStore::beside(file.clone()));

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
fn the_language_is_changed_in_the_settings_and_nothing_else() {
    let folder = Folder::new("desk-language");
    let file = folder.0.join("settings.json");
    let text = |language: &str| format!("{{\r\n\t\"mine\" :  [1.0, \"язык\"],\r\n\"language\":\"{language}\" }}\r\n");
    fs::write(&file, text("auto")).unwrap();
    let mut watcher = watcher(&file);
    let mut desk = Desk::new(LanguageStore::beside(file.clone()));
    // A look that began before the choice does not bring the old one back.
    let late = watcher.look(NOW);
    desk.choose(Language::Russian).unwrap();
    assert_eq!(desk.settings.language, Language::Russian);
    desk.take(late, NOW);
    assert_eq!(desk.settings.language, Language::Russian);
    assert_eq!(fs::read_to_string(&file).unwrap(), text("ru"));
    assert!(!folder.names().iter().any(|name| name != "settings.json" && name != "history"), "{:?}", folder.names());
    // After a new start, and when the owner changes the file by hand.
    let mut desk = Desk::new(LanguageStore::beside(file.clone()));
    assert_eq!(desk.settings.language, Language::Russian);
    fs::write(&file, text("en")).unwrap();
    desk.take(watcher.look(NOW), NOW);
    assert_eq!(desk.settings.language, Language::English);
}

#[test]
fn without_a_readable_settings_file_the_language_stands_beside_it() {
    let broken: [Option<&[u8]>; 4] =
        [None, Some(b"{\"language\":\"auto\","), Some(b"{ // mine\n\"language\":\"auto\"}"), Some(b"{\"a\":\"\xff\"}")];
    for (number, before) in broken.into_iter().enumerate() {
        let folder = Folder::new(&format!("desk-language-{number}"));
        let file = folder.0.join("own").join("settings.json");
        if let Some(before) = before {
            fs::create_dir_all(file.parent().unwrap()).unwrap();
            fs::write(&file, before).unwrap();
        }
        let mut desk = Desk::new(LanguageStore::beside(file.clone()));
        for language in [Language::English, Language::Russian] {
            desk.choose(language).unwrap();
            assert_eq!(desk.settings.language, language);
        }
        assert_eq!(fs::read(&file).ok().as_deref(), before);
        let mut desk = Desk::new(LanguageStore::beside(file.clone()));
        assert_eq!(desk.settings.language, Language::Russian);
        // The file is there and right again: it counts, and the other one goes with the next choice.
        fs::write(&file, r#"{"language":"en"}"#).unwrap();
        assert_eq!(LanguageStore::beside(file.clone()).read().unwrap(), Language::English);
        desk.choose(Language::Auto).unwrap();
        assert_eq!(fs::read_to_string(&file).unwrap(), r#"{"language":"auto"}"#);
        assert!(!file.with_file_name("language.json").exists());
        assert!(Settings::load(&file).problems.is_empty());
    }
}

#[test]
fn a_settings_file_that_cannot_be_read_now_keeps_the_language() {
    let folder = Folder::new("desk-language-held");
    let file = folder.0.join("settings.json");
    fs::write(&file, r#"{"language":"ru"}"#).unwrap();
    let mut watcher = watcher(&file);
    let mut desk = Desk::new(LanguageStore::beside(file.clone()));
    // Any trouble but "not there" and "no JSON" will do; on Windows it is mostly another program that holds the file.
    fs::remove_file(&file).unwrap();
    fs::create_dir(&file).unwrap();
    assert!(desk.choose(Language::English).is_err());
    desk.take(watcher.look(NOW), NOW);
    assert_eq!(desk.settings.language, Language::Russian);
    assert!(!file.with_file_name("language.json").exists());
}

#[test]
fn a_read_only_settings_file_is_not_replaced() {
    let folder = Folder::new("desk-language-read-only");
    let file = folder.0.join("settings.json");
    fs::write(&file, r#"{"language":"ru"}"#).unwrap();
    let mut permissions = fs::metadata(&file).unwrap().permissions();
    permissions.set_readonly(true);
    fs::set_permissions(&file, permissions).unwrap();
    let mut desk = Desk::new(LanguageStore::beside(file.clone()));
    assert_eq!(desk.choose(Language::English).unwrap_err().kind(), std::io::ErrorKind::ReadOnlyFilesystem);
    assert_eq!(desk.settings.language, Language::Russian);
    assert_eq!(fs::read_to_string(&file).unwrap(), r#"{"language":"ru"}"#);
    assert!(fs::metadata(&file).unwrap().permissions().readonly());
    // What stands there already needs no writing.
    desk.choose(Language::Russian).unwrap();
}

#[test]
fn a_settings_file_that_is_no_file_is_left_alone() {
    let folder = Folder::new("desk-language-link");
    let (file, real) = (folder.0.join("settings.json"), folder.0.join("real.json"));
    fs::write(&real, r#"{"language":"ru"}"#).unwrap();
    #[cfg(unix)]
    std::os::unix::fs::symlink(&real, &file).unwrap();
    #[cfg(unix)]
    {
        let mut desk = Desk::new(LanguageStore::beside(file.clone()));
        assert!(desk.choose(Language::English).is_err());
        assert_eq!(desk.settings.language, Language::Russian);
        assert!(fs::symlink_metadata(&file).unwrap().is_symlink());
    }
    assert_eq!(fs::read_to_string(&real).unwrap(), r#"{"language":"ru"}"#);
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
        let mut desk = Desk::demo(scene, NOW, Language::English);
        desk.take(Watcher::demo(scene, NOW).look(NOW), NOW);
        let expected = match scene {
            Scene::Paused | Scene::Finishing => Icon::Paused,
            Scene::Running | Scene::Crowded => Icon::Running,
            _ => Icon::Idle,
        };
        assert_eq!((desk.picture.icon, desk.settings.language), (expected, Language::English), "{name}");
        assert_eq!(Scene::named(name), Some(scene));
        if desk.picture.can_pause {
            desk.pause(720, NOW).unwrap();
            assert_eq!(desk.picture.icon, Icon::Paused);
            desk.resume(NOW).unwrap();
            assert_ne!(desk.picture.icon, Icon::Paused);
        }
    }
}
