//! The icon: three states, a click for the flyout, a menu for the keyboard and for the end of the program.

use crate::program::{Ask, Program, lock};
use crate::{flyout, words};
use queue_core::board::Icon;
use queue_core::place::Area;
use queue_core::source::made_up::Scene;
use std::sync::atomic::{AtomicBool, Ordering};
use tauri::image::Image;
use tauri::menu::{Menu, MenuBuilder};
use tauri::tray::{MouseButton, MouseButtonState, TrayIcon, TrayIconBuilder, TrayIconEvent};
use tauri::{AppHandle, Manager, Rect, include_image};

const ID: &str = "queue";
const OPEN: &str = "open";
const QUIT: &str = "quit";

/// What the icon shows now; it is only touched when that changes.
#[derive(Clone, Default, PartialEq)]
pub struct Shown {
    icon: Option<Icon>,
    hint: String,
    language: &'static str,
}

pub fn create(app: &AppHandle) -> tauri::Result<()> {
    // A press that closes the flyout must not open it again when the button comes up.
    let opens = AtomicBool::new(false);
    TrayIconBuilder::with_id(ID)
        .icon(picture(Icon::Idle))
        .tooltip("Test Queue")
        .menu(&menu(app, words::language(app.state::<Program>().desk().settings.language))?)
        .show_menu_on_left_click(false)
        .on_menu_event(|app, event| match event.id().as_ref() {
            OPEN => flyout::open(app),
            QUIT => app.exit(0),
            name => {
                if let Some(scene) = Scene::named(name) {
                    app.state::<Program>().ask(Ask::Show(scene));
                    flyout::open(app);
                }
            }
        })
        .on_tray_icon_event(move |tray, event| {
            let TrayIconEvent::Click { rect, button: MouseButton::Left, button_state, .. } = event else { return };
            let app = tray.app_handle();
            match button_state {
                MouseButtonState::Down => opens.store(!flyout::is_open_or_just_closed(app), Ordering::Relaxed),
                MouseButtonState::Up => {
                    lock(&app.state::<Program>().flyout).icon = Some(area(rect));
                    if opens.swap(false, Ordering::Relaxed) { flyout::open(app) } else { flyout::close(app) }
                }
            }
        })
        .build(app)?;
    Ok(())
}

/// Brings the icon, its hint and its menu up to date.
pub fn show(app: &AppHandle) {
    let program = app.state::<Program>();
    let now = {
        let desk = program.desk();
        let language = words::language(desk.settings.language);
        Shown { icon: Some(desk.picture.icon), hint: words::hint(language, &desk.picture), language }
    };
    let before = std::mem::replace(&mut *lock(&program.tray), now.clone());
    let Some(tray) = app.tray_by_id(ID).filter(|_| before != now) else { return };
    let changed = change(app, &tray, &before, &now);
    if changed.is_err() {
        *lock(&program.tray) = Shown::default(); // again at the next look
    }
}

fn change(app: &AppHandle, tray: &TrayIcon, before: &Shown, now: &Shown) -> tauri::Result<()> {
    if before.icon != now.icon {
        tray.set_icon(now.icon.map(picture))?;
    }
    if before.language != now.language {
        tray.set_menu(Some(menu(app, now.language)?))?;
    }
    tray.set_tooltip(Some(&now.hint))
}

fn menu(app: &AppHandle, language: &str) -> tauri::Result<Menu<tauri::Wry>> {
    let words = words::menu(language);
    let mut menu = MenuBuilder::new(app).text(OPEN, words.open).separator();
    if app.state::<Program>().demo {
        for (_, name) in Scene::ALL {
            menu = menu.text(name, format!("Demo: {name}"));
        }
        menu = menu.separator();
    }
    menu.text(QUIT, words.quit).build()
}

fn picture(icon: Icon) -> Image<'static> {
    match icon {
        Icon::Running => include_image!("icons/running.png"),
        Icon::Paused => include_image!("icons/paused.png"),
        Icon::Idle => include_image!("icons/idle.png"),
    }
}

fn area(rect: Rect) -> Area {
    // On Windows these are physical pixels already; the factor is not used.
    let (position, size) = (rect.position.to_physical::<f64>(1.0), rect.size.to_physical::<f64>(1.0));
    Area { x: position.x, y: position.y, width: size.width, height: size.height }
}
