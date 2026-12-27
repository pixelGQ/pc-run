fn main() {
    // Commands named here are closed to the page until `capabilities/flyout.json` allows them.
    let commands =
        &["view", "fit", "close", "pause", "stop", "resume", "autostart", "language", "pause_while_playing", "set_up"];
    let attributes = tauri_build::Attributes::new().app_manifest(tauri_build::AppManifest::new().commands(commands));
    if let Err(error) = tauri_build::try_build(attributes) {
        println!("cargo::error={error:#}");
    }
}
