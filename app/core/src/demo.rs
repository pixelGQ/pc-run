//! The demo: made-up jobs of made-up projects, a pause that lives in memory, nothing read and nothing written.

use crate::Seconds;
use crate::ends::{Ends, Known};
use crate::pause::PauseStore;
use crate::settings::{Connector, Kind, Machine, Mark, Project, Settings, Shape};
use crate::source::Source;
use crate::source::made_up::{MadeUp, Part, Scene};
use queue_engine::history::{Day, Lost, ProjectDay};

/// As many as `settings` names, in the same order.
pub fn sources(scene: Scene, now: Seconds) -> Vec<Box<dyn Source>> {
    if scene == Scene::Welcome {
        return Vec::new();
    }
    vec![Box::new(MadeUp::new(scene, Part::Queue, now)), Box::new(MadeUp::new(scene, Part::Machine, now))]
}

pub fn memory(scene: Scene, now: Seconds) -> Box<dyn Source> {
    Box::new(MadeUp::new(scene, Part::Memory, now))
}

pub fn today(scene: Scene, now: Seconds) -> Option<Day> {
    let one = |project: &str, percent, runs, usual: Seconds, longest: Seconds| ProjectDay {
        project: project.into(),
        percent,
        runs,
        usual_wait: Some(usual),
        longest_wait: Some(longest),
    };
    let day = match scene {
        Scene::Welcome | Scene::Fresh => Day::default(),
        Scene::Silent => return None,
        Scene::Crowded => Day {
            since: Some(now - 5 * 3600),
            projects: (1..=7)
                .map(|n| one(&format!("project-with-a-long-name-{n}"), 40 / n, 1200, 60 * 95, 60 * 60 * 11))
                .collect(),
            lost: vec![
                (Lost::Left, 140),
                (Lost::Machine, 9),
                (Lost::TakenBack, 7),
                (Lost::Silent, 3),
                (Lost::Other, 1),
            ],
            unknown: 1203,
            ..Day::default()
        },
        _ => Day {
            projects: vec![
                one("shop", 58, 212, 95, 17 * 60),
                one("blog", 27, 96, 34, 9 * 60),
                one("maps", 9, 41, 12, 4 * 60),
                one("notes", 6, 5, 40, 3 * 60),
            ],
            lost: vec![(Lost::Left, 3), (Lost::Machine, 2)],
            ..Day::default()
        },
    };
    Some(day)
}

/// In percent of all processors.
pub fn busy(scene: Scene) -> Option<u8> {
    match scene {
        Scene::Running => Some(64),
        Scene::Finishing => Some(41),
        Scene::Crowded => Some(100),
        Scene::Silent => None,
        _ => Some(3),
    }
}

/// The pause, and what the program knows about its end.
pub fn pause(scene: Scene, now: Seconds) -> (PauseStore, Known) {
    let pause = scene.pause(now);
    let until = pause.as_ref().and_then(|pause| pause.until).unwrap_or_default();
    let ends = match scene {
        Scene::Open => Ends::Person,
        Scene::Playing => Ends::Game,
        _ => Ends::Time,
    };
    (PauseStore::Memory(pause), Known::made_up(until, ends))
}

/// The button is offered here without a file behind it.
pub fn settings(scene: Scene) -> Settings {
    let sources = vec![
        Connector { name: "Shared queue".into(), kind: Kind::Status { folder: "C:\\Tests\\status".into() } },
        Connector {
            name: "Test machine".into(),
            kind: Kind::Greeting(Machine { port: 45000, project: "maps".into(), ..Machine::default() }),
        },
    ];
    let project = |key: &str, name: &str, color: &str, shapes| {
        let mark = Mark { place: [5.0, 5.0, 14.0, 14.0], view: [0.0, 0.0, 14.0, 14.0], shapes };
        (key.to_string(), Project { name: name.into(), color: color.into(), mark: Some(mark) })
    };
    let path = |data: &str| Shape::Path { data: data.into(), evenodd: true };
    let bar = |y, width| Shape::Rect { at: [1.0, y, width, 2.4, 1.2], turn: None };
    Settings {
        sources: if scene == Scene::Welcome { Vec::new() } else { sources },
        pause_readers_installed: scene != Scene::Welcome,
        pause_file: Some("demo".into()),
        projects: [
            project("shop", "Shop", "#7356d8", vec![path("M1 5H13L12 13H2Z"), path("M4 5A3 4 0 0 1 10 5H8.5A1.5 2.5 0 0 0 5.5 5Z")]),
            project("blog", "Blog", "ink", vec![bar(2.0, 12.0), bar(6.0, 12.0), bar(10.0, 7.0)]),
            project("maps", "Maps", "#c2269f", vec![path("M7 0.5A5 5 0 0 1 12 5.5C12 9 7 13.5 7 13.5S2 9 2 5.5A5 5 0 0 1 7 0.5ZM7 3.5A2 2 0 1 0 7 7.5A2 2 0 1 0 7 3.5Z")]),
            project("notes", "Notes", "#2f5bff", vec![path("M2 1H9L12 4V13H2ZM4 6V7.5H10V6ZM4 9V10.5H8V9Z")]),
        ]
        .into(),
        ..Settings::default()
    }
}
