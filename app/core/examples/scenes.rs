//! Prints the pictures of all demo scenes as JSON, for the preview of the page (`build/pictures.sh`).

use queue_core::desk::{Desk, Watcher};
use queue_core::settings::Language;
use queue_core::source::made_up::Scene;
use std::collections::BTreeMap;

fn main() {
    // 17:30:00 UTC; the pictures are taken in that time zone.
    let now = 1_798_047_000;
    let scenes: BTreeMap<_, _> = Scene::ALL
        .into_iter()
        .map(|(scene, name)| {
            let mut desk = Desk::demo(scene, now, Language::Auto);
            desk.take(Watcher::demo(scene, now).look(now), now);
            (name, desk.picture)
        })
        .collect();
    println!("{}", serde_json::to_string(&scenes).unwrap_or_default());
}
