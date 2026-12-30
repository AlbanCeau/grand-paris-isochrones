//! The switch of the deliberate faults (scratch copies of the engine only, written there by scripts/parity_faults.py).

use std::sync::atomic::{AtomicU32, AtomicU8, AtomicUsize, Ordering::Relaxed};

const N: usize = 40_000;
static ACTIVE: AtomicU32 = AtomicU32::new(0);
static HIT: [AtomicU8; N] = [const { AtomicU8::new(0) }; N];

/// 0: as written. k: the k-th fault of the site `id`.
#[inline]
pub fn at(id: u32, n: u32) -> u32 {
    if HIT[id as usize].load(Relaxed) == 0 {
        HIT[id as usize].store(1, Relaxed);
    }
    let k = ACTIVE.load(Relaxed).wrapping_sub(id);
    if k < n { k + 1 } else { 0 }
}

pub trait Whole: Copy {
    fn more(self) -> Self;
    fn less(self) -> Self;
}
macro_rules! whole {
    ($($t:ty),*) => { $(impl Whole for $t {
        fn more(self) -> Self { self.wrapping_add(1) }
        fn less(self) -> Self { self.saturating_sub(1) }
    })* };
}
whole!(i8, i16, i32, i64, u8, u16, u32, u64, usize, isize);
impl Whole for f64 {
    fn more(self) -> Self { self + 1.0 }
    fn less(self) -> Self { self - 1.0 }
}
impl Whole for f32 {
    fn more(self) -> Self { self + 1.0 }
    fn less(self) -> Self { self - 1.0 }
}
pub fn more<T: Whole>(x: T) -> T {
    x.more()
}
pub fn less<T: Whole>(x: T) -> T {
    x.less()
}

#[no_mangle]
pub extern "C" fn fault_set(id: u32) {
    ACTIVE.store(id, Relaxed);
}

/// The sites reached since the last call, one byte each.
#[no_mangle]
pub extern "C" fn fault_hits(out: *mut u8, n: usize) {
    for (i, h) in HIT.iter().enumerate().take(n) {
        unsafe { *out.add(i) = h.swap(0, Relaxed) };
    }
}

// a test binary has no caller: the fault from IDF_FAULT, the sites reached to IDF_FAULT_HITS when it ends
extern "C" {
    fn atexit(f: extern "C" fn()) -> i32;
}
extern "C" fn ended() {
    if let Ok(p) = std::env::var("IDF_FAULT_HITS") {
        let _ = std::fs::write(p, HIT.iter().map(|h| h.load(Relaxed)).collect::<Vec<u8>>());
    }
}
extern "C" fn started() {
    if let Some(id) = std::env::var("IDF_FAULT").ok().and_then(|v| v.parse().ok()) {
        ACTIVE.store(id, Relaxed);
    }
    if std::env::var_os("IDF_FAULT_HITS").is_some() {
        unsafe { atexit(ended) };
    }
    if let Some(gb) = std::env::var("IDF_FAULT_GB").ok().and_then(|v| v.parse::<usize>().ok()) {
        MOST.store(gb << 30, Relaxed);
    }
}
#[used]
#[cfg_attr(target_os = "macos", link_section = "__DATA,__mod_init_func")]
#[cfg_attr(target_os = "linux", link_section = ".init_array")]
static START: extern "C" fn() = started;

// a fault may ask for memory without end: the process ends instead of the machine
struct Counted;
static USED: AtomicUsize = AtomicUsize::new(0);
static MOST: AtomicUsize = AtomicUsize::new(1_500_000_000); // IDF_FAULT_GB
unsafe impl std::alloc::GlobalAlloc for Counted {
    unsafe fn alloc(&self, l: std::alloc::Layout) -> *mut u8 {
        if USED.fetch_add(l.size(), Relaxed) + l.size() > MOST.load(Relaxed) {
            std::process::abort();
        }
        std::alloc::System.alloc(l)
    }
    unsafe fn dealloc(&self, p: *mut u8, l: std::alloc::Layout) {
        USED.fetch_sub(l.size(), Relaxed);
        std::alloc::System.dealloc(p, l)
    }
}
#[global_allocator]
static MEMORY: Counted = Counted;
