//! How many processors of this PC are in use, by Windows and by all virtual machines together.

pub struct Processors {
    #[cfg(windows)]
    counter: Option<counter::Counter>,
}

impl Processors {
    #[cfg(windows)]
    pub fn new() -> Self {
        Self { counter: counter::Counter::open() }
    }

    #[cfg(not(windows))]
    pub fn new() -> Self {
        Self {}
    }

    /// The average since the last call. None: Windows does not say.
    pub fn busy(&mut self) -> Option<f64> {
        #[cfg(windows)]
        let percent = self.counter.as_ref()?.percent();
        #[cfg(not(windows))]
        let percent: Option<f64> = None;
        percent
            .filter(|percent| (0.0..=101.0).contains(percent))
            .map(|percent| (percent / 100.0 * all() * 10.0).round() / 10.0)
    }
}

impl Default for Processors {
    fn default() -> Self {
        Self::new()
    }
}

/// All processors of this PC.
pub fn all() -> f64 {
    std::thread::available_parallelism().map_or(1.0, |count| count.get() as f64)
}

#[cfg(windows)]
mod counter {
    use std::ptr::null;
    use windows_sys::Win32::System::Performance::{
        PDH_FMT_COUNTERVALUE, PDH_FMT_DOUBLE, PDH_HCOUNTER, PDH_HQUERY, PdhAddEnglishCounterW, PdhCloseQuery,
        PdhCollectQueryData, PdhGetFormattedCounterValue, PdhOpenQueryW,
    };

    /// Windows itself runs as a guest beside the others where Hyper-V is on, and its ordinary counter does not see them.
    const COUNTERS: [&str; 2] =
        ["\\Hyper-V Hypervisor Logical Processor(_Total)\\% Total Run Time", "\\Processor(_Total)\\% Processor Time"];

    pub struct Counter {
        query: PDH_HQUERY,
        counter: PDH_HCOUNTER,
    }

    impl Counter {
        pub fn open() -> Option<Self> {
            COUNTERS.iter().find_map(|name| Self::named(name))
        }

        fn named(name: &str) -> Option<Self> {
            let name: Vec<u16> = name.encode_utf16().chain([0]).collect();
            let mut one = Self { query: Default::default(), counter: Default::default() };
            // SAFETY: the pointers are to our own values and a text that ends with a zero; a query that was opened is closed
            // by `drop`, whatever comes after.
            unsafe {
                if PdhOpenQueryW(null(), 0, &mut one.query) != 0 {
                    one.query = Default::default();
                    return None;
                }
                let added = PdhAddEnglishCounterW(one.query, name.as_ptr(), 0, &mut one.counter) == 0;
                (added && PdhCollectQueryData(one.query) == 0).then_some(one)
            }
        }

        pub fn percent(&self) -> Option<f64> {
            let mut value = PDH_FMT_COUNTERVALUE::default();
            // SAFETY: the query and its counter are open as long as `self` is there; the union is read as what was asked for.
            unsafe {
                let read = PdhCollectQueryData(self.query) == 0
                    && PdhGetFormattedCounterValue(self.counter, PDH_FMT_DOUBLE, std::ptr::null_mut(), &mut value) == 0
                    && value.CStatus == 0;
                read.then_some(value.Anonymous.doubleValue)
            }
        }
    }

    impl Drop for Counter {
        fn drop(&mut self) {
            // SAFETY: closed once; an empty handle is refused by Windows.
            unsafe { PdhCloseQuery(self.query) };
        }
    }
}
