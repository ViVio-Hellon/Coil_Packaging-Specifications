//! 1 台で 1 つだけ動かす(ブラウザ版とデスクトップ版も同時に動かさない)
//!
//! 本体の錠は前の版(Python)のサーバーと同じ名前(`Local\CoilPackagingSpec_server`)。
//! 前の版がまだ動いている端末でも、二重に動かない。
use crate::app;

pub const BROWSER: &str = "browser";
pub const DESKTOP: &str = "desktop";

fn main_name() -> String {
    format!("{}_server", app::APP_ID)
}
fn marker(kind: &str) -> String {
    format!("{}.{kind}", app::APP_ID)
}

/// 握っている錠(落とすと離す)
pub struct Held(#[allow(dead_code)] sys::Lock, #[allow(dead_code)] Option<sys::Lock>);

pub enum Outcome {
    Go(Held),
    /// もう動いている(browser / desktop)
    Running(&'static str),
    /// 前の版(Python)が動いている
    Legacy,
}

pub fn acquire(kind: &'static str) -> Outcome {
    match sys::create(&main_name()) {
        Some(main) => Outcome::Go(Held(main, sys::create(&marker(kind)))),
        None => {
            // 相手が目印を作る前かもしれないので、少しだけ待って見る
            for _ in 0..20 {
                if let Some(k) = running_kind() {
                    return Outcome::Running(k);
                }
                std::thread::sleep(std::time::Duration::from_millis(50));
            }
            Outcome::Legacy
        }
    }
}

pub fn running() -> bool {
    sys::exists(&main_name())
}
pub fn running_kind() -> Option<&'static str> {
    [BROWSER, DESKTOP].into_iter().find(|k| sys::exists(&marker(k)))
}

#[cfg(windows)]
mod sys {
    use std::ffi::c_void;
    #[link(name = "kernel32")]
    extern "system" {
        fn CreateMutexW(attrs: *mut c_void, owner: i32, name: *const u16) -> *mut c_void;
        fn OpenMutexW(access: u32, inherit: i32, name: *const u16) -> *mut c_void;
        fn CloseHandle(h: *mut c_void) -> i32;
        fn GetLastError() -> u32;
    }
    pub struct Lock(*mut c_void);
    unsafe impl Send for Lock {}
    impl Drop for Lock {
        fn drop(&mut self) {
            unsafe { CloseHandle(self.0) };
        }
    }
    fn wide(name: &str) -> Vec<u16> {
        format!("Local\\{name}").encode_utf16().chain(Some(0)).collect()
    }
    pub fn create(name: &str) -> Option<Lock> {
        unsafe {
            let h = CreateMutexW(std::ptr::null_mut(), 0, wide(name).as_ptr());
            let existed = GetLastError() == 183; // ERROR_ALREADY_EXISTS
            if h.is_null() {
                return None;
            }
            let lock = Lock(h);
            if existed { None } else { Some(lock) }
        }
    }
    pub fn exists(name: &str) -> bool {
        unsafe {
            let h = OpenMutexW(0x0010_0000, 0, wide(name).as_ptr()); // SYNCHRONIZE
            if h.is_null() {
                return false;
            }
            CloseHandle(h);
            true
        }
    }
}

/// Windows 以外(試験)は runtime のファイルの錠
#[cfg(not(windows))]
mod sys {
    pub struct Lock(#[allow(dead_code)] std::fs::File);
    pub fn create(name: &str) -> Option<Lock> {
        let dir = crate::app::Paths::current().runtime;
        let _ = std::fs::create_dir_all(&dir);
        let f = std::fs::OpenOptions::new().create(true).append(true).read(true).open(dir.join(format!("{name}.lock"))).ok()?;
        f.try_lock().ok().map(|()| Lock(f))
    }
    pub fn exists(name: &str) -> bool {
        create(name).is_none()
    }
}
