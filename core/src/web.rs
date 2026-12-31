//! ブラウザ版の待ち受け(Axum・127.0.0.1 のポート0 だけ)。中身は router::handle に渡すだけ
use std::sync::{Arc, Mutex};
use std::time::Duration;

use axum::body::{to_bytes, Body};
use axum::extract::Request;
use axum::http::{Response, StatusCode};
use axum::Router;

use crate::router::{self, Transport};
use crate::services::Services;
use crate::{app, control, launch, os};

const BODY_LIMIT: usize = 64 * 1024 * 1024;

fn plain(code: StatusCode, text: &str) -> Response<Body> {
    Response::builder().status(code).header("Content-Type", "text/plain; charset=utf-8").body(Body::from(text.to_string())).unwrap()
}

async fn serve_one(svc: Arc<Services>, port: u16, req: Request) -> Response<Body> {
    let method = req.method().as_str().to_string();
    if !["GET", "HEAD", "POST", "OPTIONS"].contains(&method.as_str()) {
        return plain(StatusCode::NOT_IMPLEMENTED, "Unsupported method");
    }
    let target = req.uri().path_and_query().map(|p| p.as_str().to_string()).unwrap_or_else(|| "/".into());
    let headers: Vec<(String, String)> = req.headers().iter().filter_map(|(k, v)| Some((k.to_string(), v.to_str().ok()?.to_string()))).collect();
    let Ok(body) = to_bytes(req.into_body(), BODY_LIMIT).await else { return plain(StatusCode::PAYLOAD_TOO_LARGE, "Payload Too Large") };
    // DB を読むなど時間の掛かる仕事は別の糸で
    let r = tokio::task::spawn_blocking(move || {
        router::handle(&svc, &router::Request { method: &method, target: &target, headers: &headers, body: &body, transport: Transport::Http(port) })
    }).await;
    let Ok(r) = r else { return plain(StatusCode::INTERNAL_SERVER_ERROR, "internal") };
    let mut b = Response::builder().status(r.status).header("Server", "CoilPackagingSpec");
    for (k, v) in r.headers {
        b = b.header(k, v);
    }
    b.body(Body::from(r.body)).unwrap_or_else(|_| plain(StatusCode::INTERNAL_SERVER_ERROR, "internal"))
}

/// ブラウザ版を動かす(終わるまで戻らない)
pub fn run(svc: Arc<Services>, open_browser: bool) -> Result<(), String> {
    let rt = tokio::runtime::Builder::new_multi_thread().enable_all().build().map_err(|e| e.to_string())?;
    let why = Arc::new(Mutex::new("不明".to_string()));
    let served = rt.block_on(async {
        let listener = tokio::net::TcpListener::bind((app::HOST, 0)).await.map_err(|e| format!("待ち受けを始められません: {e}"))?;
        let port = listener.local_addr().map_err(|e| e.to_string())?.port();
        let url = format!("http://{}:{port}/", app::HOST);
        svc.port.store(port, std::sync::atomic::Ordering::SeqCst);
        let stop = Arc::new(tokio::sync::Notify::new());
        let (s2, w2) = (stop.clone(), why.clone());
        svc.set_stop_hook(move |reason| {
            *w2.lock().unwrap_or_else(|e| e.into_inner()) = reason.into();
            s2.notify_one();
        });
        let (s3, handler) = (svc.clone(), svc.clone());
        let app = Router::new().fallback(move |req: Request| serve_one(handler.clone(), port, req));
        launch::started(&svc, &url);
        control::ready(&url);
        if !control::launcher() {
            control::out_line(&url);
            if open_browser && !os::shell_open(&url) {
                let _ = webbrowser::open(&url);
            }
        }
        let quit = async move {
            tokio::select! {
                _ = tokio::signal::ctrl_c() => s3.serverlog.info("Ctrl+C を受けました"),
                _ = stop.notified() => {}
            }
        };
        // 返事を返し終えるまで少し待って終わる(開いたままの接続は待たない)
        tokio::select! {
            r = async { axum::serve(listener, app).await } => r.map_err(|e| e.to_string()),
            _ = quit => {
                tokio::time::sleep(Duration::from_millis(300)).await;
                Ok(())
            }
        }
    });
    rt.shutdown_timeout(Duration::from_secs(1));
    let why = why.lock().unwrap_or_else(|e| e.into_inner()).clone();
    launch::finish(&svc, &why);
    served
}
