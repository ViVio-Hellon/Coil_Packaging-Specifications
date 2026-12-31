//! コイル包装仕様表示の業務の処理(Python 版 app/・app_core/ を移したもの)
//!
//! ```text
//! 画面(web/) ─▶ router::handle ─▶ form(包装仕様表示) / maintenance(マスタ整備) / monitor・logout(状態)
//!                               ─▶ table(SQLite・Access・一時保存) ─▶ 梱包資材マスタ(読むだけ)
//! ```
pub mod access;
pub mod app;
pub mod config;
pub mod control;
pub mod cp932;
pub mod csvio;
pub mod form;
pub mod instance;
pub mod launch;
pub mod logout;
pub mod maintenance;
pub mod monitor;
pub mod os;
pub mod pyjson;
pub mod router;
pub mod services;
pub mod settings_file;
pub mod sheet;
pub mod sqlite;
pub mod table;
pub mod vba;
pub mod verify;
pub mod web;
pub use serde_json::Value;
