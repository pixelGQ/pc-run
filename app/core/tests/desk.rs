use queue_core::board::Icon;
use queue_core::choices::Choices;
use queue_core::desk::{Desk, Watcher, clean_up, set_up};
use queue_core::ends::Ends;
use queue_core::pause::Pause;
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

const HOUR: i64 = 3600;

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
    let mut desk = Desk::new(&file);

    write(false);
    desk.take(watcher.look(NOW), NOW);
    assert!(!desk.picture.can_pause);
    assert!(desk.pause(Some(NOW + HOUR), NOW).is_err() && desk.pause(None, NOW).is_err() && desk.resume(NOW).is_err());
    assert!(!pause.exists());

    write(true);
    desk.take(watcher.look(NOW), NOW);
    for until in [NOW - HOUR, NOW, NOW + 59, NOW + 12 * HOUR + 1] {
        assert!(desk.pause(Some(until), NOW).is_err());
    }
    assert!(!pause.exists());
    desk.pause(Some(NOW + HOUR), NOW).unwrap();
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

    desk.pause(None, NOW).unwrap();
    clean_up(&file).unwrap();
    assert!(!pause.exists());
    clean_up(&file).unwrap();
    clean_up(&folder.0.join("none.json")).unwrap();
}

/// Settings with a pause file, and a desk that has looked at them.
fn ready(folder: &Folder) -> (Watcher, Desk) {
    let file = folder.0.join("settings.json");
    let settings = json!({"pause_file": folder.0.join("pause.json"), "pause_readers_installed": true});
    fs::write(&file, settings.to_string()).unwrap();
    let mut watcher = watcher(&file);
    let mut desk = Desk::new(&file);
    desk.take(watcher.look(NOW), NOW);
    (watcher, desk)
}

fn pause(since: i64, until: i64) -> Option<Pause> {
    Some(Pause { since, until: Some(until), stop: false })
}

#[test]
fn a_pause_gets_another_end() {
    let folder = Folder::new("desk-another-end");
    let (_, mut desk) = ready(&folder);
    desk.pause(Some(NOW + 60), NOW).unwrap();
    desk.pause(Some(NOW + 3 * HOUR), NOW + 30).unwrap();
    assert_eq!(desk.picture.pause, pause(NOW, NOW + 3 * HOUR));
    desk.pause(Some(NOW + HOUR), NOW + 40).unwrap();
    assert_eq!(desk.picture.pause, pause(NOW, NOW + HOUR));
    // Whoever reads the file counts 12 hours from the beginning, so it follows a late end.
    let now = NOW + HOUR - 1;
    desk.pause(Some(now + 12 * HOUR), now).unwrap();
    assert_eq!(desk.picture.pause, pause(now, now + 12 * HOUR));
    // The one after it is a new one.
    desk.resume(now).unwrap();
    desk.pause(Some(now + 2 * HOUR), now + HOUR).unwrap();
    assert_eq!(desk.picture.pause, pause(now + HOUR, now + 2 * HOUR));
}

#[test]
fn until_the_person_goes_on() {
    let folder = Folder::new("desk-open");
    let (mut watcher, mut desk) = ready(&folder);
    desk.pause(None, NOW).unwrap();
    assert_eq!(desk.picture.pause, pause(NOW, NOW + 12 * HOUR)); // in the file it has an end all the same
    desk.take(watcher.look(NOW + 5), NOW + 5);
    assert_eq!(desk.picture.pause_ends, Ends::Person);
    // Somebody else has written another one.
    fs::remove_file(folder.0.join("pause.json")).unwrap();
    let other = r#"{"protocol":1,"since":"2026-12-23T04:26:40Z","until":"2026-12-23T05:26:40Z","stop":false}"#;
    fs::write(folder.0.join("pause.json"), other).unwrap();
    desk.take(watcher.look(NOW + 10), NOW + 10);
    assert_eq!((desk.picture.pause.clone(), desk.picture.pause_ends), (pause(NOW, NOW + HOUR), Ends::Time));
    desk.pause(None, NOW + 20).unwrap();
    desk.pause(Some(NOW + HOUR), NOW + 30).unwrap();
    assert_eq!(desk.picture.pause_ends, Ends::Time);
}

#[test]
fn running_tests_are_only_stopped_when_asked() {
    let folder = Folder::new("desk-stop");
    let (mut watcher, mut desk) = ready(&folder);
    assert!(desk.stop(NOW).is_err()); // there is no pause
    desk.pause(None, NOW).unwrap();
    assert_eq!(desk.picture.pause, pause(NOW, NOW + 12 * HOUR));
    desk.stop(NOW + 60).unwrap();
    let stopped = |until| Some(Pause { since: NOW, until: Some(until), stop: true });
    assert_eq!((desk.picture.pause.clone(), desk.picture.pause_ends), (stopped(NOW + 12 * HOUR), Ends::Person));
    desk.take(watcher.look(NOW + 70), NOW + 70);
    desk.pause(Some(NOW + HOUR), NOW + 80).unwrap();
    assert_eq!(desk.picture.pause, stopped(NOW + HOUR));
    // The next pause lets them end again.
    desk.resume(NOW + 90).unwrap();
    desk.pause(Some(NOW + HOUR), NOW + 100).unwrap();
    assert_eq!(desk.picture.pause, pause(NOW + 100, NOW + HOUR));
}

/// The number of a game in Steam.
const GAME: u32 = 7;

/// A look at the files and the word which game runs, as the program does it every few seconds.
fn look(watcher: &mut Watcher, desk: &mut Desk, playing: bool, now: i64) -> (Option<Pause>, Ends) {
    desk.take(watcher.look(now), now);
    desk.play(playing.then_some(GAME), now);
    (desk.picture.pause.clone(), desk.picture.pause_ends)
}

/// Its pause reaches half an hour ahead of the look that has written it.
fn of_a_game(since: i64, written: i64) -> (Option<Pause>, Ends) {
    (pause(since, written + HOUR / 2), Ends::Game)
}

#[test]
fn a_game_brings_its_pause_and_takes_it_away() {
    let folder = Folder::new("desk-game");
    let (mut watcher, mut desk) = ready(&folder);
    let mut look = |desk: &mut Desk, playing, now| look(&mut watcher, desk, playing, now);
    assert_eq!(look(&mut desk, false, NOW), (None, Ends::Time));
    assert_eq!(look(&mut desk, true, NOW + 10), of_a_game(NOW + 10, NOW + 10));
    assert_eq!(look(&mut desk, true, NOW + 300), of_a_game(NOW + 10, NOW + 10));
    assert_eq!(look(&mut desk, true, NOW + 310), of_a_game(NOW + 10, NOW + 310));
    assert_eq!(look(&mut desk, false, NOW + 320), (None, Ends::Time));
    assert!(!folder.0.join("pause.json").exists() && !folder.0.join("pause-ends.json").exists());

    // The program starts anew during a game, and still knows whose pause it is.
    look(&mut desk, true, NOW + 400);
    let mut desk = Desk::new(&folder.0.join("settings.json"));
    assert_eq!(look(&mut desk, true, NOW + 410).1, Ends::Game);
    let mut desk = Desk::new(&folder.0.join("settings.json"));
    assert_eq!(look(&mut desk, false, NOW + 420), (None, Ends::Time));

    // When the program ends, nobody would end it later.
    look(&mut desk, true, NOW + 430);
    desk.leave(NOW + 431);
    assert!(!folder.0.join("pause.json").exists());
}

#[test]
fn a_game_leaves_the_persons_pause_alone_until_it_runs_out() {
    let folder = Folder::new("desk-game-person");
    let (mut watcher, mut desk) = ready(&folder);
    let mut look = |desk: &mut Desk, playing, now| look(&mut watcher, desk, playing, now);
    desk.pause(None, NOW).unwrap();
    assert_eq!(look(&mut desk, true, NOW + 10), (pause(NOW, NOW + 12 * HOUR), Ends::Person));
    assert_eq!(look(&mut desk, false, NOW + 20), (pause(NOW, NOW + 12 * HOUR), Ends::Person));
    desk.leave(NOW + 21);
    assert!(folder.0.join("pause.json").exists());
    desk.resume(NOW + 22).unwrap();
    // One that runs out during a game goes over into that of the game, before a test can start in between.
    desk.pause(Some(NOW + 100), NOW + 30).unwrap();
    assert_eq!(look(&mut desk, true, NOW + 54), (pause(NOW + 30, NOW + 100), Ends::Time));
    assert_eq!(look(&mut desk, true, NOW + 55), of_a_game(NOW + 30, NOW + 55));
    // One that they make during the game is theirs.
    desk.pause(Some(NOW + HOUR), NOW + 130).unwrap();
    assert_eq!(look(&mut desk, false, NOW + 140), (pause(NOW + 30, NOW + HOUR), Ends::Time));
}

#[test]
fn a_game_that_lasts() {
    let folder = Folder::new("desk-game-lasts");
    let (mut watcher, mut desk) = ready(&folder);
    look(&mut watcher, &mut desk, true, NOW);
    // The PC sleeps in the middle of the game.
    let mut now = NOW + 11 * HOUR;
    assert_eq!(look(&mut watcher, &mut desk, true, now), of_a_game(now, now));
    // A forgotten one does not hold the tests for days.
    for _ in 0..12 * 60 - 2 {
        now += 60;
        desk.play(Some(GAME), now);
        assert_eq!(desk.picture.pause_ends, Ends::Game);
    }
    desk.play(Some(GAME), now + 60);
    assert_eq!(desk.picture.pause, None);
    desk.play(Some(GAME), now + 70);
    assert_eq!(desk.picture.pause, None);
}

#[test]
fn tests_that_go_on_during_a_game_go_on_until_the_next_one() {
    let folder = Folder::new("desk-game-refused");
    let (mut watcher, mut desk) = ready(&folder);
    look(&mut watcher, &mut desk, true, NOW);
    desk.resume(NOW + 5).unwrap();
    assert_eq!(look(&mut watcher, &mut desk, true, NOW + 10).0, None);
    // After a new start of the program, too.
    let mut desk = Desk::new(&folder.0.join("settings.json"));
    assert_eq!(look(&mut watcher, &mut desk, true, NOW + 20).0, None);
    // Another game comes right after it.
    desk.play(Some(GAME + 1), NOW + 30);
    assert_eq!(desk.picture.pause_ends, Ends::Game);
    // Somebody else removes the file before its end: that is an answer, too.
    fs::remove_file(folder.0.join("pause.json")).unwrap();
    for now in [NOW + 40, NOW + 2 * HOUR] {
        desk.play(Some(GAME + 1), now);
        assert!(!folder.0.join("pause.json").exists());
    }
    desk.play(None, NOW + 2 * HOUR + 10);
    desk.play(Some(GAME + 1), NOW + 2 * HOUR + 20);
    assert!(folder.0.join("pause.json").exists());
}

#[test]
fn a_broken_settings_file_leaves_a_pause_in_the_persons_hands() {
    let folder = Folder::new("desk-broken-settings");
    let (mut watcher, mut desk) = ready(&folder);
    desk.pause(Some(NOW + HOUR), NOW).unwrap();
    desk.set_pause_while_playing(false).unwrap();
    look(&mut watcher, &mut desk, true, NOW + 10);
    fs::write(folder.0.join("settings.json"), "{").unwrap();
    assert_eq!(look(&mut watcher, &mut desk, true, NOW + 20).0, pause(NOW, NOW + HOUR));
    assert!(desk.picture.can_pause && desk.settings.problems == ["settings.json"]);
    desk.resume(NOW + 21).unwrap();
    // What was switched off stays so.
    assert_eq!(look(&mut watcher, &mut desk, true, NOW + 30).0, None);
}

#[test]
fn the_switch_for_games_stands_in_the_settings() {
    let folder = Folder::new("desk-game-switch");
    let (mut watcher, mut desk) = ready(&folder);
    let file = folder.0.join("settings.json");
    let mut look = |desk: &mut Desk, playing, now| look(&mut watcher, desk, playing, now);
    desk.set_pause_while_playing(false).unwrap();
    assert!(!Settings::load(&file).pause_while_playing && Settings::load(&file).problems.is_empty());
    assert_eq!(look(&mut desk, true, NOW).0, None);
    desk.set_pause_while_playing(true).unwrap();
    assert_eq!(look(&mut desk, true, NOW + 10).1, Ends::Game);
    desk.set_pause_while_playing(false).unwrap();
    assert_eq!(look(&mut desk, true, NOW + 20).0, None);
    desk.set_pause_while_playing(true).unwrap();
    assert_eq!(look(&mut desk, true, NOW + 30).1, Ends::Game);
    look(&mut desk, false, NOW + 40);

    // Where nobody reads the pause file there is no pause, and without settings no switch.
    fs::write(&file, json!({"pause_file": folder.0.join("pause.json")}).to_string()).unwrap();
    assert_eq!(look(&mut desk, true, NOW + 50).0, None);
    fs::remove_file(&file).unwrap();
    assert!(desk.set_pause_while_playing(false).is_err() && desk.settings.pause_while_playing);
}

#[test]
fn a_game_whose_pause_cannot_be_written_is_told() {
    let folder = Folder::new("desk-game-trouble");
    let (mut watcher, mut desk) = ready(&folder);
    fs::create_dir(folder.0.join("pause.json")).unwrap();
    assert_eq!(look(&mut watcher, &mut desk, true, NOW).0, None);
    assert_eq!(desk.trouble(), Some("pause"));
    look(&mut watcher, &mut desk, false, NOW + 10);
    assert_eq!(desk.trouble(), None); // the game is over
    look(&mut watcher, &mut desk, true, NOW + 20);
    fs::remove_dir(folder.0.join("pause.json")).unwrap();
    assert_eq!(look(&mut watcher, &mut desk, true, NOW + 30).1, Ends::Game);
    assert_eq!(desk.trouble(), None);
}

#[test]
fn what_went_wrong_unseen_is_told_until_it_goes_well() {
    let folder = Folder::new("desk-trouble");
    let (mut watcher, mut desk) = ready(&folder);
    fs::create_dir(folder.0.join("pause.json")).unwrap();
    assert!(desk.pause(None, NOW).is_err() && desk.picture.pause.is_none());
    desk.trouble = Some("pause");
    look(&mut watcher, &mut desk, false, NOW + 10);
    assert_eq!(desk.trouble(), Some("pause"));
    fs::remove_dir(folder.0.join("pause.json")).unwrap();
    desk.pause(None, NOW + 20).unwrap();
    assert_eq!(desk.trouble(), None);
}

#[test]
fn the_language_is_changed_in_the_settings_and_nothing_else() {
    let folder = Folder::new("desk-language");
    let file = folder.0.join("settings.json");
    let text = |language: &str| format!("{{\r\n\t\"mine\" :  [1.0, \"язык\"],\r\n\"language\":\"{language}\" }}\r\n");
    fs::write(&file, text("auto")).unwrap();
    let mut watcher = watcher(&file);
    let mut desk = Desk::new(&file);
    // A look that began before the choice does not bring the old one back.
    let late = watcher.look(NOW);
    desk.set_language(Language::Russian).unwrap();
    assert_eq!(desk.settings.language, Language::Russian);
    desk.take(late, NOW);
    assert_eq!(desk.settings.language, Language::Russian);
    assert_eq!(fs::read_to_string(&file).unwrap(), text("ru"));
    assert!(!folder.names().iter().any(|name| name != "settings.json" && name != "history"), "{:?}", folder.names());
    // After a new start, and when the owner changes the file by hand.
    let mut desk = Desk::new(&file);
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
        let mut desk = Desk::new(&file);
        for language in [Language::English, Language::Russian] {
            desk.set_language(language).unwrap();
            assert_eq!(desk.settings.language, language);
        }
        assert_eq!(fs::read(&file).ok().as_deref(), before);
        let mut desk = Desk::new(&file);
        assert_eq!(desk.settings.language, Language::Russian);
        // The file is there and right again: it counts, and the other one goes with the next choice.
        fs::write(&file, r#"{"language":"en"}"#).unwrap();
        assert_eq!(Choices::beside(file.clone()).read().unwrap().language, Language::English);
        desk.set_language(Language::Auto).unwrap();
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
    let mut desk = Desk::new(&file);
    // Any trouble but "not there" and "no JSON" will do; on Windows it is mostly another program that holds the file.
    fs::remove_file(&file).unwrap();
    fs::create_dir(&file).unwrap();
    assert!(desk.set_language(Language::English).is_err());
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
    let mut desk = Desk::new(&file);
    assert_eq!(desk.set_language(Language::English).unwrap_err().kind(), std::io::ErrorKind::ReadOnlyFilesystem);
    assert_eq!(desk.settings.language, Language::Russian);
    assert_eq!(fs::read_to_string(&file).unwrap(), r#"{"language":"ru"}"#);
    assert!(fs::metadata(&file).unwrap().permissions().readonly());
    // What stands there already needs no writing.
    desk.set_language(Language::Russian).unwrap();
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
        let mut desk = Desk::new(&file);
        assert!(desk.set_language(Language::English).is_err());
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
            Scene::Paused | Scene::Open | Scene::Playing | Scene::Finishing => Icon::Paused,
            Scene::Running | Scene::Crowded => Icon::Running,
            _ => Icon::Idle,
        };
        assert_eq!((desk.picture.icon, desk.settings.language), (expected, Language::English), "{name}");
        assert_eq!(Scene::named(name), Some(scene));
        let ends = match scene {
            Scene::Open => Ends::Person,
            Scene::Playing => Ends::Game,
            _ => Ends::Time,
        };
        assert_eq!(desk.picture.pause_ends, ends);
        if desk.picture.can_pause {
            desk.pause(None, NOW).unwrap();
            assert_eq!((desk.picture.icon, desk.picture.pause_ends), (Icon::Paused, Ends::Person));
            desk.resume(NOW).unwrap();
            assert_ne!(desk.picture.icon, Icon::Paused);
        }
    }
}
