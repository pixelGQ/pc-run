//! Which game of Steam runs. Two values of Steam's own in this user's registry say so; they are only read.

/// Its number in Steam.
#[cfg(windows)]
pub fn plays() -> Option<u32> {
    use windows_registry::CURRENT_USER;
    let number = |key: &str, name: &str| CURRENT_USER.open(key).and_then(|key| key.get_u32(name)).unwrap_or(0);
    let game = number(r"Software\Valve\Steam", "RunningAppID");
    // A Steam that broke off leaves the number of its last game behind, so it has to be there itself.
    (game != 0 && is_steam(number(r"Software\Valve\Steam\ActiveProcess", "pid"))).then_some(game)
}

/// Windows gives the number of a process that has ended to another one, so its program counts, too.
#[cfg(windows)]
fn is_steam(process: u32) -> bool {
    use windows_sys::Win32::Foundation::CloseHandle;
    use windows_sys::Win32::System::Threading::{
        GetExitCodeProcess, OpenProcess, PROCESS_NAME_WIN32, PROCESS_QUERY_LIMITED_INFORMATION,
        QueryFullProcessImageNameW,
    };
    const STILL_RUNS: u32 = 259;
    let (mut path, mut length, mut code) = ([0_u16; 1024], 1024, 0);
    // SAFETY: `length` is that of `path`, which gets at most so many characters; the handle is closed once, and only if there is one.
    let is_known = unsafe {
        let handle = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, 0, process);
        if handle.is_null() {
            return false;
        }
        let is_known = GetExitCodeProcess(handle, &mut code) != 0
            && QueryFullProcessImageNameW(handle, PROCESS_NAME_WIN32, path.as_mut_ptr(), &mut length) != 0;
        CloseHandle(handle);
        is_known
    };
    let program = || String::from_utf16_lossy(&path[..length as usize]).to_lowercase();
    is_known && code == STILL_RUNS && program().ends_with(r"\steam.exe")
}

#[cfg(not(windows))]
pub fn plays() -> Option<u32> {
    None
}
