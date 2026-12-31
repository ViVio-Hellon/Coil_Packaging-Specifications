//! OS とのやりとり(クリップボード・既定のアプリで開く・窓を出さずに動かす)
use std::process::Command;

/// 黒い窓を出さずに動かす
pub fn hidden_command(exe: &str) -> Command {
    #[allow(unused_mut)]
    let mut c = Command::new(exe);
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        c.creation_flags(0x0800_0000); // CREATE_NO_WINDOW
    }
    c
}

/// %名前% を環境変数の値に置き換える
pub fn expand_env(s: &str) -> String {
    let mut out = String::new();
    let mut rest = s;
    while let Some(a) = rest.find('%') {
        let Some(b) = rest[a + 1..].find('%').map(|i| a + 1 + i) else { break };
        out.push_str(&rest[..a]);
        match std::env::var(&rest[a + 1..b]) {
            Ok(v) => {
                out.push_str(&v);
                rest = &rest[b + 1..];
            }
            Err(_) => {
                out.push_str(&rest[a..b]);
                rest = &rest[b..];
            }
        }
    }
    out + rest
}

/// 既定のアプリ(ブラウザ・エクスプローラー)で開く
#[cfg(windows)]
pub fn shell_open(target: &str) -> bool {
    use std::ffi::c_void;
    #[link(name = "shell32")]
    extern "system" {
        fn ShellExecuteW(hwnd: *mut c_void, op: *const u16, file: *const u16, args: *const u16, dir: *const u16, show: i32) -> isize;
    }
    let w = |s: &str| s.encode_utf16().chain(Some(0)).collect::<Vec<u16>>();
    let (op, file) = (w("open"), w(target));
    unsafe { ShellExecuteW(std::ptr::null_mut(), op.as_ptr(), file.as_ptr(), std::ptr::null(), std::ptr::null(), 1) > 32 }
}
#[cfg(not(windows))]
pub fn shell_open(target: &str) -> bool {
    Command::new("xdg-open").arg(target).stdout(std::process::Stdio::null()).stderr(std::process::Stdio::null()).spawn().is_ok()
}

/// クリップボードへ入れる(画面側でのコピーに失敗したときの最後の手段)
#[cfg(windows)]
pub fn set_clipboard(text: &str) -> bool {
    use std::ffi::c_void;
    #[link(name = "user32")]
    extern "system" {
        fn OpenClipboard(h: *mut c_void) -> i32;
        fn EmptyClipboard() -> i32;
        fn SetClipboardData(f: u32, h: *mut c_void) -> *mut c_void;
        fn CloseClipboard() -> i32;
    }
    #[link(name = "kernel32")]
    extern "system" {
        fn GlobalAlloc(flags: u32, n: usize) -> *mut c_void;
        fn GlobalLock(h: *mut c_void) -> *mut c_void;
        fn GlobalUnlock(h: *mut c_void) -> i32;
        fn GlobalFree(h: *mut c_void) -> *mut c_void;
    }
    let data: Vec<u16> = text.encode_utf16().chain(Some(0)).collect();
    unsafe {
        if !(0..10).any(|i| {
            if i > 0 {
                std::thread::sleep(std::time::Duration::from_millis(50));
            }
            OpenClipboard(std::ptr::null_mut()) != 0
        }) {
            return false;
        }
        let ok = (|| {
            if EmptyClipboard() == 0 {
                return false;
            }
            let h = GlobalAlloc(2, data.len() * 2); // GMEM_MOVEABLE
            if h.is_null() {
                return false;
            }
            let p = GlobalLock(h);
            if p.is_null() {
                GlobalFree(h);
                return false;
            }
            std::ptr::copy_nonoverlapping(data.as_ptr(), p as *mut u16, data.len());
            GlobalUnlock(h);
            if SetClipboardData(13, h).is_null() {
                GlobalFree(h); // CF_UNICODETEXT
                return false;
            }
            true
        })();
        CloseClipboard();
        ok
    }
}
#[cfg(not(windows))]
pub fn set_clipboard(_: &str) -> bool {
    false
}
