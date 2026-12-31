//! コイル包装仕様表示(exe は 1 つ)
//!
//! ```text
//! CoilPackagingSpec.exe                    デスクトップ版: 窓 ──app://localhost/…──▶ coil-core(ポートを開かない)
//! CoilPackagingSpec.exe --browser          ブラウザ版: 127.0.0.1 のポート0 で待ち受け、ブラウザで開く
//!                      --browser --diagnose  設定と DB の読込を確かめて表示してから、ブラウザ版を動かす(start.bat)
//! CoilPackagingSpec.exe --status [--text]  状態   0 = 使える / 2 = 準備中 / 1 = 動いていない
//! CoilPackagingSpec.exe --stop [--force]   停止   0 = 止めた / 3 = 処理中・未保存 / 1 = 失敗
//! CoilPackagingSpec.exe --verify <フォルダー>  VBA の実行結果(tools\vba)と照合  0 = すべて一致 / 1 = 不一致 / 2 = 実行できない
//! … --launcher-protocol 1                  ランチャー管理下(標準出力に通知を書く。連携契約 v1)
//! ```
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Mutex;
use std::thread;
use std::time::Duration;

use coil_core::instance::{self, Outcome, BROWSER, DESKTOP};
use coil_core::router::{self, Transport};
use coil_core::{app, control, launch, os, verify, web};
use tauri::http::Response;
use tauri::{AppHandle, Manager, WebviewUrl, WebviewWindowBuilder, WindowEvent};

const START_URL: &str = if cfg!(windows) { "http://app.localhost/" } else { "app://localhost/" };
/// 画面が窓の × を受け取ったか
static CLOSE_ACKED: AtomicBool = AtomicBool::new(false);
static WHY: Mutex<String> = Mutex::new(String::new());

fn set_why(text: &str) {
    let mut w = WHY.lock().unwrap_or_else(|e| e.into_inner());
    if w.is_empty() {
        *w = text.into();
    }
}

/// 画面なしの exe をコンソールから起こしたとき、そのコンソールに書けるようにする。
/// 標準出力がパイプ・ファイルのとき(ランチャー・bat の取り込み)は触らない
#[cfg(windows)]
fn attach_console() {
    #[link(name = "kernel32")]
    extern "system" {
        fn GetStdHandle(n: u32) -> isize;
        fn AttachConsole(pid: u32) -> i32;
    }
    unsafe {
        let h = GetStdHandle(-11i32 as u32);
        if h == 0 || h == -1 {
            AttachConsole(u32::MAX);
        }
    }
}
#[cfg(not(windows))]
fn attach_console() {}

/// 起動できない理由を見せる。ランチャー管理下と、COIL_QUIET=1(自動の確認)では窓を出さない
fn notice(text: &str) {
    eprintln!("{text}");
    if control::launcher() || std::env::var("COIL_QUIET").is_ok_and(|v| v == "1") {
        return;
    }
    #[cfg(windows)]
    unsafe {
        #[link(name = "user32")]
        extern "system" {
            fn MessageBoxW(h: isize, text: *const u16, caption: *const u16, kind: u32) -> i32;
        }
        let w = |s: &str| s.encode_utf16().chain(Some(0)).collect::<Vec<u16>>();
        MessageBoxW(0, w(text).as_ptr(), w(app::DISPLAY_NAME).as_ptr(), 0x40);
    }
}

/// もう動いているとき。戻り値は終了コード
fn already(kind: &'static str, running: Option<&'static str>, open_browser: bool) -> i32 {
    let refuse = |text: &str| {
        control::emit_error(kind, "already_running_other_mode", text);
        notice(text);
        2
    };
    match running {
        None => refuse("前の版が動いています。画面の［終了］か stop.bat で止めてから、もう一度起動してください。"),
        Some(k) if k != kind => refuse(if k == DESKTOP { "デスクトップ版が動いています。そちらの窓を使ってください。" } else { "ブラウザ版が動いています。画面の［終了］で終えてから開いてください。" }),
        Some(_) => {
            let s = control::wait_ready(Duration::from_secs(30));
            let Some(pid) = s.pid.filter(|_| s.state != "starting") else {
                control::emit_error(kind, "internal", "もう動いている方の準備が終わりません。");
                notice("もう動いている方の準備が終わりません。少し待ってからもう一度起動してください。");
                return 1;
            };
            if kind == BROWSER {
                control::emit("ready", kind, pid, json(&format!(r#"{{"reused":true,"url":"{}"}}"#, s.url)));
                if !control::launcher() && open_browser {
                    os::shell_open(&s.url); // 動いている画面を開くだけ
                }
            } else {
                control::emit("ready", kind, pid, json(r#"{"reused":true}"#));
                focus_window(pid);
            }
            0
        }
    }
}
fn json(text: &str) -> coil_core::Value {
    text.parse().unwrap_or_default()
}

/// 動いている方の窓を前に出す
#[cfg(windows)]
#[repr(C)]
struct Found {
    pid: u32,
    window: isize,
}
#[cfg(windows)]
fn focus_window(pid: u32) {
    #[link(name = "user32")]
    extern "system" {
        fn EnumWindows(f: extern "system" fn(isize, *mut Found) -> i32, p: *mut Found) -> i32;
        fn GetWindowThreadProcessId(h: isize, pid: *mut u32) -> u32;
        fn IsWindowVisible(h: isize) -> i32;
        fn IsIconic(h: isize) -> i32;
        fn ShowWindow(h: isize, cmd: i32) -> i32;
        fn SetForegroundWindow(h: isize) -> i32;
    }
    extern "system" fn find(h: isize, p: *mut Found) -> i32 {
        unsafe {
            let mut pid = 0;
            GetWindowThreadProcessId(h, &mut pid);
            if pid == (*p).pid && IsWindowVisible(h) != 0 {
                (*p).window = h;
                return 0;
            }
            1
        }
    }
    unsafe {
        let mut p = Found { pid, window: 0 };
        EnumWindows(find, &mut p);
        if p.window != 0 {
            if IsIconic(p.window) != 0 {
                ShowWindow(p.window, 9); // SW_RESTORE
            }
            SetForegroundWindow(p.window);
        }
    }
}
#[cfg(not(windows))]
fn focus_window(_: u32) {}

fn run_browser(open: bool, console: bool) -> i32 {
    let _held = match instance::acquire(BROWSER) {
        Outcome::Go(h) => h,
        Outcome::Running(k) => return already(BROWSER, Some(k), open),
        Outcome::Legacy => return already(BROWSER, None, open),
    };
    let svc = match launch::prepare(BROWSER, console) {
        Ok(s) => s,
        Err(e) => {
            control::emit_error(BROWSER, "config_error", &e);
            notice(&e);
            return 1;
        }
    };
    control::begin(svc.clone());
    match web::run(svc, open) {
        Ok(()) => 0,
        Err(e) => {
            control::emit_error(BROWSER, "bind_failed", &e);
            notice(&e);
            1
        }
    }
}

#[tauri::command]
fn close_ack() {
    CLOSE_ACKED.store(true, Ordering::SeqCst);
}
/// 止めると困る理由(処理中・未保存)。無ければ null
#[tauri::command]
fn stop_reason() -> Option<String> {
    control::busy_reason()
}
#[tauri::command]
fn quit(app: AppHandle) {
    set_why("窓を閉じた");
    app.exit(0);
}

fn run_desktop() -> i32 {
    let held = match instance::acquire(DESKTOP) {
        Outcome::Go(h) => h,
        Outcome::Running(k) => return already(DESKTOP, Some(k), false),
        Outcome::Legacy => return already(DESKTOP, None, false),
    };
    let svc = match launch::prepare(DESKTOP, false) {
        Ok(s) => s,
        Err(e) => {
            control::emit_error(DESKTOP, "config_error", &e);
            notice(&e);
            return 1;
        }
    };
    control::begin(svc.clone());
    let pages = svc.clone();
    let hook = svc.clone();
    let built = tauri::Builder::default()
        .invoke_handler(tauri::generate_handler![close_ack, stop_reason, quit])
        // 画面の要求を業務の処理へ(ポートを使わない)
        .register_asynchronous_uri_scheme_protocol("app", move |_ctx, req, responder| {
            let svc = pages.clone();
            thread::spawn(move || {
                let target = req.uri().path_and_query().map(|p| p.as_str().to_string()).unwrap_or_else(|| "/".into());
                let r = router::handle(&svc, &router::Request { method: req.method().as_str(), target: &target, headers: &[], body: req.body(), transport: Transport::Bridge });
                let mut b = Response::builder().status(r.status);
                for (k, v) in r.headers {
                    b = b.header(k, v);
                }
                responder.respond(b.body(r.body).unwrap_or_default());
            });
        })
        .setup(move |a| {
            let h = a.handle().clone();
            hook.set_stop_hook(move |why| {
                set_why(why);
                let h = h.clone();
                thread::spawn(move || {
                    thread::sleep(Duration::from_millis(300)); // 画面への返事を返してから
                    h.exit(0);
                });
            });
            let mut w = WebviewWindowBuilder::new(a, "main", WebviewUrl::CustomProtocol(START_URL.parse()?))
                .title(app::DISPLAY_NAME)
                .inner_size(1280.0, 860.0)
                .min_inner_size(720.0, 520.0)
                .data_directory(app::Paths::current().base.join("webview2")); // ほかのファイルと同じ、端末ごとの場所に
            // WebView2 の標準の環境変数(確認のときだけ使う)。Tauri が自分の指定で上書きするため、足して渡す
            if let Ok(extra) = std::env::var("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS") {
                w = w.additional_browser_args(&format!("--disable-features=msWebOOUI,msPdfOOUI,msSmartScreenProtection {extra}"));
            }
            w.build()?;
            launch::started(&hook, "");
            Ok(())
        })
        .on_window_event(|window, event| {
            if let WindowEvent::CloseRequested { api, .. } = event {
                // 画面に訊く(保存していない変更があれば確かめる)。画面が受けなければそのまま閉じる
                api.prevent_close();
                CLOSE_ACKED.store(false, Ordering::SeqCst);
                let a = window.app_handle().clone();
                if let Some(w) = a.get_webview_window("main") {
                    let _ = w.eval("window.AppDesktop ? AppDesktop.closeRequested() : window.__TAURI__.core.invoke('quit')");
                }
                thread::spawn(move || {
                    thread::sleep(Duration::from_millis(2500));
                    if !CLOSE_ACKED.load(Ordering::SeqCst) {
                        set_why("窓を閉じた（画面が答えない）");
                        a.exit(0);
                    }
                });
            }
        })
        .build(tauri::generate_context!());
    let a = match built {
        Ok(a) => a,
        Err(e) => {
            let text = format!("窓を作れませんでした: {e}");
            control::emit_error(DESKTOP, "internal", &text);
            launch::finish(&svc, &text);
            notice(&text);
            return 1;
        }
    };
    let mut held = Some(held);
    a.run(move |_, event| {
        if let tauri::RunEvent::Exit = event {
            let why = WHY.lock().unwrap_or_else(|e| e.into_inner()).clone();
            launch::finish(&svc, if why.is_empty() { "窓を閉じた" } else { &why });
            held.take();
        }
    });
    0
}

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let has = |f: &str| args.iter().any(|a| a == f);
    control::set_launcher(args.windows(2).any(|w| w[0] == "--launcher-protocol" && w[1] == "1"));
    if ["--status", "--stop", "--version", "--diagnose", "--check", "--verify"].iter().any(|f| has(f)) {
        attach_console();
    }
    let say = |(line, code): (String, i32)| {
        control::out_line(&line);
        code
    };
    let code = if has("--version") {
        say((format!("{} {}", app::DISPLAY_NAME, app::VERSION), 0))
    } else if has("--status") {
        say(control::status(has("--text")))
    } else if has("--stop") {
        say(control::stop(has("--force")))
    } else if has("--check") {
        i32::from(!launch::diagnose())
    } else if let Some(k) = args.iter().position(|a| a == "--verify") {
        verify::main(&args[k + 1..])
    } else if has("--browser") {
        if has("--diagnose") && !launch::diagnose() {
            control::out_line("[診断] 問題があります。上の NG を確認してください（起動は続けます）");
        }
        run_browser(!has("--no-browser"), has("--diagnose"))
    } else {
        run_desktop()
    };
    std::process::exit(code);
}
