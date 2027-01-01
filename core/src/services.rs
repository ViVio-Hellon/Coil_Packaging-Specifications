//! 起動中に 1 つだけ持つもの(設定・読込・画面・見張り・ログ)
use std::path::PathBuf;
use std::sync::atomic::{AtomicU16, Ordering};
use std::sync::{Arc, Mutex, RwLock};
use std::time::Duration;

use serde_json::{json, Value};

use crate::app::{self, Paths};
use crate::config::{self, AppConfig, CoilSettings, CompatSettings, ConfigError, MaintSettings};
use crate::form::Store;
use crate::logout::{Log, Output};
use crate::maintenance::Maintenance;
use crate::monitor::{Jobs, Monitor, RealClock};
use crate::settings_file;
use crate::table::{Reader, Source};
use crate::vba::Engine;

pub struct Configs {
    pub app: AppConfig,
    pub coil: CoilSettings,
    pub coil_rev: String,
    pub compat: CompatSettings,
    pub maint: MaintSettings,
}
impl Configs {
    pub fn load() -> Result<Configs, ConfigError> {
        let app = config::load_app()?;
        let coil_rev = settings_file::revision("coilmaster.json");
        Ok(Configs { app, coil: config::load_coil()?, coil_rev, compat: config::load_compat()?, maint: config::load_maint()? })
    }
}

type StopHook = Box<dyn Fn(&str) + Send + Sync>;

pub struct Services {
    pub cfg: AppConfig,
    pub mode: &'static str,
    pub paths: Paths,
    pub out: Arc<Output>,
    pub applog: Log,
    pub serverlog: Log,
    pub engine: Arc<Engine>,
    pub jobs: Arc<Jobs>,
    pub monitor: Monitor,
    pub forms: Store,
    pub maintenance: Maintenance,
    pub instance_id: String,
    pub started_at: String,
    pub port: AtomicU16,
    current: RwLock<(Arc<CoilSettings>, Arc<Reader>)>,
    rev: Mutex<String>,
    /// (止め方, 止め方が決まる前に届いた停止の理由)
    stop: Mutex<(Option<StopHook>, Option<String>)>,
}

fn reader(s: &CoilSettings, paths: &Paths, log: &Log) -> Arc<Reader> {
    Arc::new(Reader::new(Source::from_settings(s, paths, log), s.data_cache_minutes, log.clone()))
}

impl Services {
    pub fn new(c: Configs, mode: &'static str, paths: Paths, out: Arc<Output>) -> Result<Arc<Services>, String> {
        let applog = out.logger("app");
        let engine = Arc::new(Engine::new(&c.compat)?);
        applog.info(format!("文字列比較エンジン: {}", crate::pyjson::log_text(&engine.describe())));
        applog.info(format!("包装仕様マスタの読込元: {}（{}）", c.coil.source_label(), c.coil.db_path()));
        let output = if c.maint.output_dir.is_empty() { paths.output_dir() } else { PathBuf::from(&c.maint.output_dir) };
        let jobs = Arc::new(Jobs::default());
        let mut monitor = c.app.monitor.clone();
        // デスクトップ版は窓を閉じたときに終わるので、画面の合図では終わらない
        monitor.auto_exit_enabled &= mode == "browser";
        Ok(Arc::new(Services {
            monitor: Monitor::new(monitor, jobs.clone(), out.logger("monitor"), Box::new(RealClock::default())),
            maintenance: Maintenance::new(c.maint, output, engine.clone(), applog.clone()),
            current: RwLock::new((Arc::new(c.coil.clone()), reader(&c.coil, &paths, &applog))),
            rev: Mutex::new(c.coil_rev), cfg: c.app, mode, serverlog: out.logger("server"), applog, engine, jobs, forms: Store::default(),
            instance_id: app::hex_id(), started_at: app::stamp(app::DATETIME), port: AtomicU16::new(0), stop: Mutex::default(), paths, out,
        }))
    }

    pub fn settings(&self) -> Arc<CoilSettings> {
        self.current.read().unwrap_or_else(|e| e.into_inner()).0.clone()
    }
    pub fn reader(&self) -> Arc<Reader> {
        self.current.read().unwrap_or_else(|e| e.into_inner()).1.clone()
    }

    /// coilmaster.json が(別の PC などで)変わっていたら読み直す。書きかけ・誤りなら前の設定のまま
    pub fn refresh_settings(&self) {
        let now = settings_file::revision("coilmaster.json");
        let mut rev = self.rev.lock().unwrap_or_else(|e| e.into_inner());
        if now.is_empty() || now == *rev {
            return;
        }
        match config::load_coil() {
            Err(e) => self.applog.warn(format!("[設定] coilmaster.json を読み直せませんでした（前の設定を使います）: {e}")),
            Ok(new) => {
                let before = self.settings().db_path();
                let r = reader(&new, &self.paths, &self.applog);
                self.applog.info(format!("[設定] coilmaster.json の変更を反映しました（DB: {before} → {}）", new.db_path()));
                *self.current.write().unwrap_or_else(|e| e.into_inner()) = (Arc::new(new), r);
                *rev = now;
            }
        }
    }

    pub fn record(&self, event: &str, ok: bool, message: &str, detail: Value) {
        self.out.record(event, ok, message, detail);
    }

    /// 画面が開いていて、保存していない変更があるか
    pub fn unsaved(&self) -> bool {
        self.monitor.open_pages().iter().any(|(dirty, sheet)| *dirty || (!sheet.is_empty() && self.maintenance.unsaved(sheet)))
    }

    /// 閉じた画面が残した、保存していない整備があるか(閉じたタブを開き直せば続きができる)
    pub fn left_unsaved(&self) -> bool {
        self.monitor.visits().left().iter().any(|s| self.maintenance.unsaved(s))
    }
    /// 自分からは終わらない理由になる、保存していないものがあるか
    fn keep_for_unsaved(&self) -> bool {
        self.monitor.known_pages().iter().any(|(dirty, sheet)| *dirty || (!sheet.is_empty() && self.maintenance.unsaved(sheet))) || self.left_unsaved()
    }

    pub fn set_stop_hook(&self, f: impl Fn(&str) + Send + Sync + 'static) {
        let mut s = self.stop.lock().unwrap_or_else(|e| e.into_inner());
        if let Some(why) = s.1.take() {
            f(&why);
        }
        s.0 = Some(Box::new(f));
    }
    pub fn request_stop(&self, why: &str) {
        self.serverlog.info(format!("停止要求: {why}"));
        let mut s = self.stop.lock().unwrap_or_else(|e| e.into_inner());
        match &s.0 {
            Some(f) => f(why),
            None => s.1 = Some(why.into()),
        }
    }

    /// 見回りを始める
    pub fn start_watch(self: &Arc<Self>) {
        let me = self.clone();
        let c = &self.cfg.monitor;
        let limit = if c.background_timeout_sec == 0 { "無期限".to_string() } else { c.background_timeout_sec.to_string() };
        self.out.logger("monitor").info(format!("監視開始 auto_exit={} idle={:.1}分 背景失効={limit}秒", self.monitor.cfg.auto_exit_enabled, c.auto_exit_idle_minutes));
        std::thread::spawn(move || loop {
            std::thread::sleep(Duration::from_secs_f64(me.monitor.cfg.watchdog_interval_sec));
            if let (_, Some(why)) = me.monitor.tick_with(me.keep_for_unsaved()) {
                me.request_stop(&why);
            }
        });
    }

    pub fn health(&self, full: bool) -> Value {
        let mut v = json!({
            "app_id": app::APP_ID, "app_name": self.cfg.app_name, "version": app::VERSION, "instance_id": self.instance_id, "ready": true, "stage": "ready",
        });
        if full {
            for (k, x) in [
                ("pid", json!(std::process::id())), ("port", json!(self.port.load(Ordering::SeqCst))), ("started_at", json!(self.started_at)),
                ("app_root", json!(app::root().display().to_string())), ("local_dir", json!(self.paths.base.display().to_string())),
                ("monitor", self.cfg.monitor.to_client()), ("mode", json!(self.mode)),
            ] {
                v[k] = x;
            }
        }
        v
    }
}
