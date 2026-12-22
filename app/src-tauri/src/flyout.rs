//! The window above the taskbar. It exists only while it is open: closing it destroys the web view.

use crate::program::{Ask, Program, lock};
use queue_core::place::{self, Area};
use std::thread;
use std::time::{Duration, Instant};
use tauri::webview::NewWindowResponse;
use tauri::{AppHandle, Manager, PhysicalPosition, PhysicalSize, WebviewUrl, WebviewWindow, WebviewWindowBuilder};

const LABEL: &str = "flyout";
/// In the units of the page; Windows' scaling comes on top.
const WIDTH: f64 = 368.0;
const FIRST_HEIGHT: f64 = 420.0;
const HEIGHTS: std::ops::RangeInclusive<f64> = 120.0..=640.0;
const MARGIN: f64 = 12.0;
/// The page says how high it is and is then shown. If it never does, the window comes all the same.
const PATIENCE: Duration = Duration::from_secs(4);
/// The click on the icon that closes the flyout takes the focus away first; it must not open it again.
const SAME_CLICK: Duration = Duration::from_millis(400);

#[derive(Default)]
pub struct State {
    /// Where the icon was when it was last clicked, in physical pixels.
    pub icon: Option<Area>,
    height: f64,
    shown: bool,
    closed: Option<Instant>,
    /// Looks in a row that found another window in front.
    behind: u8,
}

pub fn is_open(app: &AppHandle) -> bool {
    app.get_webview_window(LABEL).is_some()
}

/// Whether a press on the icon now means "close".
pub fn is_open_or_just_closed(app: &AppHandle) -> bool {
    let just_closed = lock(&app.state::<Program>().flyout).closed.is_some_and(|time| time.elapsed() < SAME_CLICK);
    just_closed || is_open(app)
}

/// Opens it, or brings an open one to the front. The window is made on a thread of its own: on Windows a web view
/// that is made inside an event handler never finishes.
pub fn open(app: &AppHandle) {
    let app = app.clone();
    thread::spawn(move || {
        if let Some(window) = app.get_webview_window(LABEL) {
            let _ = window.set_focus();
            return;
        }
        {
            let program = app.state::<Program>();
            let mut state = lock(&program.flyout);
            *state = State { height: FIRST_HEIGHT, icon: state.icon, ..State::default() };
        }
        let window = WebviewWindowBuilder::new(&app, LABEL, WebviewUrl::App("index.html".into()))
            .title("Test Queue")
            .inner_size(WIDTH, FIRST_HEIGHT)
            .visible(false)
            .decorations(false)
            .shadow(true)
            .resizable(false)
            .maximizable(false)
            .minimizable(false)
            .skip_taskbar(true)
            .always_on_top(true)
            .on_navigation(|url| url.scheme() == "tauri" || url.host_str() == Some("tauri.localhost"))
            .on_new_window(|_, _| NewWindowResponse::Deny)
            .build();
        // Two quick starts: the second one finds the name taken, and the first window is there.
        let Ok(window) = window else { return };
        app.state::<Program>().ask(Ask::Look);
        thread::sleep(PATIENCE);
        if !lock(&app.state::<Program>().flyout).shown && is_open(&app) {
            let _ = show(&app, &window);
        }
    });
}

pub fn fit(app: &AppHandle, height: f64) -> tauri::Result<()> {
    let Some(window) = app.get_webview_window(LABEL) else { return Ok(()) };
    if height.is_finite() {
        lock(&app.state::<Program>().flyout).height = height.clamp(*HEIGHTS.start(), *HEIGHTS.end());
    }
    show(app, &window)
}

/// Puts the window in its place, and the first time makes it visible.
fn show(app: &AppHandle, window: &WebviewWindow) -> tauri::Result<()> {
    let (icon, height, shown) = {
        let program = app.state::<Program>();
        let mut state = lock(&program.flyout);
        (state.icon, state.height, std::mem::replace(&mut state.shown, true))
    };
    let monitor = match icon {
        Some(icon) => app.monitor_from_point(icon.x + icon.width / 2.0, icon.y + icon.height / 2.0)?,
        None => None,
    };
    let Some(monitor) = monitor.map_or_else(|| app.primary_monitor(), |monitor| Ok(Some(monitor)))? else {
        return window.show();
    };
    let (work, scale) = (monitor.work_area(), monitor.scale_factor());
    let work = Area {
        x: work.position.x.into(),
        y: work.position.y.into(),
        width: work.size.width.into(),
        height: work.size.height.into(),
    };
    let area = place::flyout(icon, work, WIDTH * scale, height * scale, MARGIN * scale);
    // First the place: on a screen with another scaling Windows changes the size on the way.
    window.set_position(PhysicalPosition::new(area.x as i32, area.y as i32))?;
    window.set_size(PhysicalSize::new(area.width as u32, area.height as u32))?;
    if !shown {
        window.show()?;
        window.set_focus()?;
    }
    Ok(())
}

pub fn close(app: &AppHandle) {
    if let Some(window) = app.get_webview_window(LABEL) {
        let _ = window.destroy();
    }
}

pub fn closed(app: &AppHandle) {
    let program = app.state::<Program>();
    let mut state = lock(&program.flyout);
    state.shown = false;
    state.closed = Some(Instant::now());
}

/// The focus also leaves for a moment when it goes from the window to its web view, so this looks twice.
pub fn close_when_left(app: &AppHandle) {
    let app = app.clone();
    thread::spawn(move || {
        thread::sleep(Duration::from_millis(100));
        let shown = lock(&app.state::<Program>().flyout).shown;
        if shown && app.get_webview_window(LABEL).is_some_and(|window| !is_in_front(&window)) {
            close(&app);
        }
    });
}

/// A window that never got the focus cannot lose it. Called at every look: behind another window twice in a row, it closes.
pub fn close_when_forgotten(app: &AppHandle) {
    let Some(window) = app.get_webview_window(LABEL) else { return };
    let front = is_in_front(&window);
    let forgotten = {
        let program = app.state::<Program>();
        let mut state = lock(&program.flyout);
        state.behind = if state.shown && !front { state.behind + 1 } else { 0 };
        state.behind >= 2
    };
    if forgotten {
        close(app);
    }
}

#[cfg(windows)]
fn is_in_front(window: &WebviewWindow) -> bool {
    use windows_sys::Win32::UI::WindowsAndMessaging::GetForegroundWindow;
    // SAFETY: takes nothing and gives a handle that is only compared.
    window.hwnd().is_ok_and(|own| own.0 == unsafe { GetForegroundWindow() })
}

#[cfg(not(windows))]
fn is_in_front(window: &WebviewWindow) -> bool {
    window.is_focused().unwrap_or(true)
}
