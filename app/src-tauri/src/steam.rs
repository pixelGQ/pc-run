//! Whether a game of Steam runs. Two values of Steam's own in this user's registry say so; they are only read.

#[cfg(windows)]
pub fn plays() -> bool {
    use windows_registry::CURRENT_USER;
    let number = |key: &str, name: &str| CURRENT_USER.open(key).and_then(|key| key.get_u32(name)).unwrap_or(0);
    // A Steam that broke off leaves the number of its last game behind, so it has to be alive.
    number(r"Software\Valve\Steam", "RunningAppID") != 0 && is_alive(number(r"Software\Valve\Steam\ActiveProcess", "pid"))
}

#[cfg(windows)]
fn is_alive(process: u32) -> bool {
    use windows_sys::Win32::Foundation::{CloseHandle, ERROR_ACCESS_DENIED, GetLastError, WAIT_TIMEOUT};
    use windows_sys::Win32::System::Threading::{OpenProcess, PROCESS_SYNCHRONIZE, WaitForSingleObject};
    // SAFETY: only numbers go in; the handle is closed once, and only if there is one.
    unsafe {
        let handle = OpenProcess(PROCESS_SYNCHRONIZE, 0, process);
        if handle.is_null() {
            return GetLastError() == ERROR_ACCESS_DENIED; // it is there, with more rights than this program
        }
        let runs = WaitForSingleObject(handle, 0) == WAIT_TIMEOUT;
        CloseHandle(handle);
        runs
    }
}

#[cfg(not(windows))]
pub fn plays() -> bool {
    false
}
