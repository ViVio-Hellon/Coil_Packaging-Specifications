//! 画面の出入り(閉じた・裏に回った・戻った)と、起動直後の停止
use std::sync::{Arc, Mutex};

use coil_core::config::MonitorConfig;
use coil_core::monitor::{Clock, Jobs, Monitor, Visits};

struct Fake(Arc<Mutex<f64>>);
impl Clock for Fake {
    fn wall(&self) -> f64 { *self.0.lock().unwrap() }
    fn mono(&self) -> f64 { *self.0.lock().unwrap() }
}

#[test]
fn a_late_hidden_signal_does_not_reopen_a_closed_page() {
    // 閉じた → 裏に回った(離れる途中)
    let mut v = Visits::default();
    assert!(v.accept("a", Some(1), false));
    assert!(v.close("a", Some(2), ""));
    assert!(!v.accept("a", Some(3), true));
    // 閉じる前に送った合図が、あとから届く
    assert!(!v.accept("a", Some(1), false));
    // 裏に回った → 閉じた(順番が逆)
    let mut v = Visits::default();
    assert!(v.accept("a", Some(3), true) && v.close("a", Some(2), "") && !v.accept("a", Some(4), true));
    // 番号の無い合図
    let mut v = Visits::default();
    assert!(v.close("a", None, "") && !v.accept("a", None, true) && v.accept("a", None, false));
}

#[test]
fn a_page_that_really_returned_counts_as_open() {
    let mut v = Visits::default();
    assert!(v.close("a", Some(2), "s1"));
    assert_eq!(v.left(), ["s1"]);
    assert!(v.accept("a", Some(4), false));
    v.arrive("s1");
    assert!(v.left().is_empty());
    // 「閉じた」が、戻ってきた合図より遅れて届く
    let mut v = Visits::default();
    assert!(v.accept("a", Some(4), false) && !v.close("a", Some(2), ""));
    // ほかの画面には影響しない
    assert!(v.accept("b", Some(1), true));
}

#[test]
fn unsaved_work_keeps_the_tool_running() {
    let t = Arc::new(Mutex::new(1000.0));
    let m = Monitor::new(MonitorConfig::default(), Arc::new(Jobs::default()), coil_core::logout::Log::none(), Box::new(Fake(t.clone())));
    let run = |unsaved: bool, sec: f64| {
        let mut out = None;
        for _ in 0..(sec / 5.0) as usize {
            *t.lock().unwrap() += 5.0;
            out = out.or(m.tick_with(unsaved).1);
        }
        out
    };
    assert!(run(true, 24.0 * 3600.0).is_none());
    assert!(run(false, 29.0 * 60.0).is_none()); // 保存してから、決めた長さを数える
    assert!(run(false, 2.0 * 60.0).is_some());
}
