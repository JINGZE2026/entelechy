// Entelechy desktop client — Tauri v2 native shell.
//
// Responsibilities of this Rust layer:
//  * Bundle & launch the Python backend as a sidecar (or fall back to a system
//    install during development) so a double-click on the app icon brings up the
//    whole product — no terminal required.
//  * Wait until the backend is reachable, then tell the frontend its base URL.
//  * Provide a system tray, a global shortcut, and basic crash-restart.
//
// All UI lives in the React frontend (src/). This layer only wires native bits.

use std::process::Command;
use std::str::FromStr;
use std::sync::Mutex;
use std::time::{Duration, Instant};

use tauri::{Emitter, Manager};
use tauri_plugin_global_shortcut::{GlobalShortcutExt, Shortcut};
use tauri_plugin_shell::ShellExt;
use tauri_plugin_shell::process::CommandChild;
use tauri_plugin_updater::UpdaterExt;

const BACKEND_PORT: &str = "18755";

struct AppState {
    /// Handle to the running backend child process (None when not started).
    backend: Mutex<Option<CommandChild>>,
    /// Base URL the frontend should talk to (set once the backend is reachable).
    backend_url: Mutex<String>,
    /// Legacy embedded browser webview (right-side inspector panel; label `browser`).
    browser: Mutex<Option<tauri::Webview>>,
    /// Last URL loaded by the workspace browser tab (label `ws-browser`); used to
    /// attach a URL to document-title-change events.
    ws_browser_url: Mutex<String>,
}

#[tauri::command]
fn get_backend_url(state: tauri::State<AppState>) -> String {
    state.backend_url.lock().unwrap().clone()
}

#[tauri::command]
fn get_app_version() -> String {
    env!("CARGO_PKG_VERSION").to_string()
}

#[derive(serde::Serialize)]
struct NativeUpdateInfo {
    version: String,
    current_version: String,
    body: Option<String>,
    date: Option<String>,
}

/// Check the signed Tauri updater channel (latest.json attached to releases).
#[tauri::command]
async fn check_native_update(app: tauri::AppHandle) -> Result<Option<NativeUpdateInfo>, String> {
    let updater = app.updater().map_err(|e| e.to_string())?;
    let update = updater.check().await.map_err(|e| e.to_string())?;
    Ok(update.map(|u| NativeUpdateInfo {
        version: u.version,
        current_version: u.current_version,
        body: u.body,
        date: u.date.map(|d| d.to_string()),
    }))
}

/// Download, verify the signature, install the update and relaunch.
#[tauri::command]
async fn install_native_update(app: tauri::AppHandle) -> Result<bool, String> {
    let updater = app.updater().map_err(|e| e.to_string())?;
    let Some(update) = updater.check().await.map_err(|e| e.to_string())? else {
        return Ok(false);
    };
    update
        .download_and_install(|_chunk_len, _content_len| {}, || {})
        .await
        .map_err(|e| e.to_string())?;
    app.restart();
}

#[tauri::command]
fn set_tray_status(app: tauri::AppHandle, text: String) {
    if let Some(tray) = app.tray_by_id("entelechy-tray") {
        let _ = tray.set_tooltip(Some(&text));
    }
}

fn daemon_plist_path() -> Option<std::path::PathBuf> {
    std::env::var("HOME").ok().map(|home| {
        std::path::Path::new(&home)
            .join("Library/LaunchAgents/ai.entelechy.backend.plist")
    })
}

fn daemon_installed() -> bool {
    daemon_plist_path().map(|p| p.is_file()).unwrap_or(false)
}

/// Ask launchd to (re)start the installed daemon, then wait briefly for the
/// port. Returns true when something is listening.
fn kickstart_daemon(port: &str) -> bool {
    let uid = Command::new("id")
        .arg("-u")
        .output()
        .ok()
        .and_then(|out| String::from_utf8(out.stdout).ok())
        .map(|s| s.trim().to_string())
        .unwrap_or_else(|| "501".to_string());
    let label = format!("gui/{uid}/ai.entelechy.backend");
    let _ = Command::new("launchctl")
        .args(["kickstart", "-k", &label])
        .status();
    let deadline = Instant::now() + Duration::from_secs(8);
    while Instant::now() < deadline {
        if port_is_alive(port) {
            return true;
        }
        std::thread::sleep(Duration::from_millis(250));
    }
    port_is_alive(port)
}

// ---------------------------------------------------------------------------
// Native webview navigation guard: every WKWebView navigation (initial load,
// redirect hops, JS location changes) is checked against the backend SSRF
// policy. Obvious loopback/private literals are blocked even when the backend
// is unreachable; the backend check fails open only when it cannot be reached
// (the API it protects would be down anyway).
// ---------------------------------------------------------------------------

fn host_is_local_literal(host: &str) -> bool {
    let h = host
        .trim_start_matches('[')
        .trim_end_matches(']')
        .to_ascii_lowercase();
    if h == "localhost"
        || h == "localhost.localdomain"
        || h == "metadata.google.internal"
        || h == "host.docker.internal"
        || h.ends_with(".localhost")
        || h.ends_with(".local")
        || h.ends_with(".internal")
    {
        return true;
    }
    if let Ok(ip) = h.parse::<std::net::IpAddr>() {
        return match ip {
            std::net::IpAddr::V4(v4) => {
                v4.is_loopback() || v4.is_private() || v4.is_link_local() || v4.is_unspecified() || v4.is_broadcast()
            }
            std::net::IpAddr::V6(v6) => v6.is_loopback() || v6.is_unspecified(),
        };
    }
    // Non-canonical IPv4 literals (2130706433, 0x7f000001) resolve to loopback.
    let numeric = if let Some(hex) = h.strip_prefix("0x") {
        u32::from_str_radix(hex, 16).ok()
    } else if h.chars().all(|c| c.is_ascii_digit()) {
        h.parse::<u32>().ok()
    } else {
        None
    };
    if let Some(n) = numeric {
        let v4 = std::net::Ipv4Addr::from(n);
        return v4.is_loopback() || v4.is_private() || v4.is_link_local() || v4.is_unspecified();
    }
    false
}

fn percent_encode_query(s: &str) -> String {
    let mut out = String::new();
    for b in s.bytes() {
        match b {
            b'A'..=b'Z' | b'a'..=b'z' | b'0'..=b'9' | b'-' | b'_' | b'.' | b'~' => out.push(b as char),
            _ => out.push_str(&format!("%{b:02X}")),
        }
    }
    out
}

fn backend_policy_allows(target: &url::Url) -> bool {
    use std::io::{Read, Write};
    let port: u16 = std::env::var("ENTELECHY_PORT")
        .ok()
        .and_then(|p| p.parse().ok())
        .unwrap_or(18755);
    let addr = format!("127.0.0.1:{port}");
    let Ok(sock_addr) = addr.parse::<std::net::SocketAddr>() else {
        return true;
    };
    let Ok(mut stream) =
        std::net::TcpStream::connect_timeout(&sock_addr, Duration::from_millis(400))
    else {
        return true;
    };
    let _ = stream.set_read_timeout(Some(Duration::from_millis(900)));
    let _ = stream.set_write_timeout(Some(Duration::from_millis(400)));
    let encoded = percent_encode_query(target.as_str());
    let request = format!(
        "GET /security/network-policy/check?url={encoded} HTTP/1.0\r\nHost: 127.0.0.1:{port}\r\nConnection: close\r\n\r\n"
    );
    if stream.write_all(request.as_bytes()).is_err() {
        return true;
    }
    let mut body = String::new();
    if stream.read_to_string(&mut body).is_err() {
        return true;
    }
    if body.contains("\"allowed\":false") {
        return false;
    }
    true
}

fn navigation_allowed(target: &url::Url) -> bool {
    if target.scheme() != "http" && target.scheme() != "https" {
        return true;
    }
    let Some(host) = target.host_str() else {
        return true;
    };
    if host_is_local_literal(host) {
        return false;
    }
    backend_policy_allows(target)
}

// ---------------------------------------------------------------------------
// Embedded browser: a real child webview (WKWebView on macOS) added to the main
// window, positioned over the sidebar's browser panel. This is a genuine
// browser — full JS, login, cookies, XHR — unlike an iframe/proxy.
// ---------------------------------------------------------------------------

#[tauri::command]
fn open_browser(
    app: tauri::AppHandle,
    url: String,
    x: f64,
    y: f64,
    w: f64,
    h: f64,
) -> Result<(), String> {
    use tauri::webview::WebviewBuilder;
    let window = app
        .get_window("main")
        .ok_or_else(|| "no main window".to_string())?;
    let state = app.state::<AppState>();
    let mut guard = state.browser.lock().unwrap();
    let parsed = url::Url::parse(&url).map_err(|e| e.to_string())?;
    if guard.is_none() {
        let app_handle = app.clone();
        let builder = WebviewBuilder::new("browser", tauri::WebviewUrl::External(parsed))
            .on_navigation(navigation_allowed)
            .on_page_load(move |_wv, _payload| {
                let _ = app_handle.emit("browser-loaded", ());
            });
        let wv = window
            .add_child(
                builder,
                tauri::LogicalPosition::new(x, y),
                tauri::LogicalSize::new(w, h),
            )
            .map_err(|e| e.to_string())?;
        *guard = Some(wv);
    } else if let Some(wv) = guard.as_ref() {
        let _ = wv.navigate(parsed);
        let _ = wv.set_position(tauri::LogicalPosition::new(x, y));
        let _ = wv.set_size(tauri::LogicalSize::new(w, h));
    }
    Ok(())
}

#[tauri::command]
fn set_browser_bounds(app: tauri::AppHandle, x: f64, y: f64, w: f64, h: f64) -> Result<(), String> {
    let state = app.state::<AppState>();
    let guard = state.browser.lock().unwrap();
    if let Some(wv) = guard.as_ref() {
        let _ = wv.set_position(tauri::LogicalPosition::new(x, y));
        let _ = wv.set_size(tauri::LogicalSize::new(w, h));
    }
    Ok(())
}

#[tauri::command]
fn navigate_browser(app: tauri::AppHandle, url: String) -> Result<(), String> {
    let state = app.state::<AppState>();
    let guard = state.browser.lock().unwrap();
    if let Some(wv) = guard.as_ref() {
        let parsed = url::Url::parse(&url).map_err(|e| e.to_string())?;
        let _ = wv.navigate(parsed);
    }
    Ok(())
}

#[tauri::command]
fn browser_nav(app: tauri::AppHandle, action: String) -> Result<(), String> {
    let script = match action.as_str() {
        "back" => "history.back()",
        "forward" => "history.forward()",
        _ => "location.reload()",
    };
    // 工作区网页标签（ws-browser）优先；否则回退到旧版右侧面板的 webview。
    if let Some(wv) = app.get_webview(WS_BROWSER_LABEL) {
        let _ = wv.eval(script);
        return Ok(());
    }
    let state = app.state::<AppState>();
    let guard = state.browser.lock().unwrap();
    if let Some(wv) = guard.as_ref() {
        let _ = wv.eval(script);
    }
    Ok(())
}

#[tauri::command]
fn close_browser(app: tauri::AppHandle) -> Result<(), String> {
    let state = app.state::<AppState>();
    let mut guard = state.browser.lock().unwrap();
    if let Some(wv) = guard.take() {
        let _ = wv.close();
    }
    Ok(())
}

// ---------------------------------------------------------------------------
// Workspace browser tab (「网页」标签): a dedicated child webview labelled
// `ws-browser`, kept alive while switching between browser tabs, closed when
// the workspace leaves the browser tab. Upsert semantics make a stale webview
// from a previous mount reusable instead of failing with "label already exists".
// ---------------------------------------------------------------------------

/// Label of the workspace browser child webview (distinct from the legacy
/// right-side inspector's `browser` webview).
const WS_BROWSER_LABEL: &str = "ws-browser";

/// 桌面内置浏览器 UA：默认 WKWebView UA 缺少 `Version/… Safari/…` 后缀，
/// 百度等站点会判定为不支持的客户端而陷入 JS 校验死循环 / 验证码页，故使用完整 Safari UA。
const WS_BROWSER_UA: &str = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.6 Safari/605.1.15";

/// Payload of the `browser-loaded` event. `phase` is `"started"` or `"finished"`.
#[derive(Clone, serde::Serialize)]
struct BrowserLoadedPayload {
    url: String,
    title: String,
    phase: &'static str,
}

/// Persistent profile directory for the built-in browser (cookies / logins
/// survive closing and reopening the tab).
fn browser_profile_dir(app: &tauri::AppHandle) -> std::path::PathBuf {
    app.path()
        .app_data_dir()
        .unwrap_or_else(|_| std::env::temp_dir().join("entelechy"))
        .join("browser-profile")
}

fn emit_browser_loaded(app: &tauri::AppHandle, url: &str, title: &str, phase: &'static str) {
    let _ = app.emit(
        "browser-loaded",
        BrowserLoadedPayload {
            url: url.to_string(),
            title: title.to_string(),
            phase,
        },
    );
}

/// Create or reuse the workspace browser webview (`ws-browser`) at the given
/// logical bounds. When the label already exists (stale child from a previous
/// mount), reuse it: reposition + navigate instead of erroring out.
#[tauri::command]
fn browser_open(
    app: tauri::AppHandle,
    url: String,
    x: f64,
    y: f64,
    w: f64,
    h: f64,
) -> Result<(), String> {
    use tauri::webview::{PageLoadEvent, WebviewBuilder};
    let window = app
        .get_window("main")
        .ok_or_else(|| "no main window".to_string())?;
    let target = if url.trim().is_empty() {
        "about:blank".to_string()
    } else {
        url
    };
    let parsed = url::Url::parse(&target).map_err(|e| e.to_string())?;

    // Upsert: reuse an existing `ws-browser` child (never fail on duplicate label).
    if let Some(existing) = app.get_webview(WS_BROWSER_LABEL) {
        let _ = existing.set_position(tauri::LogicalPosition::new(x, y));
        let _ = existing.set_size(tauri::LogicalSize::new(w, h));
        let _ = existing.show();
        existing.navigate(parsed).map_err(|e| e.to_string())?;
        return Ok(());
    }

    let app_for_load = app.clone();
    let app_for_title = app.clone();
    let builder = WebviewBuilder::new(WS_BROWSER_LABEL, tauri::WebviewUrl::External(parsed))
        .data_directory(browser_profile_dir(&app))
        .user_agent(WS_BROWSER_UA)
        .on_navigation(navigation_allowed)
        .on_page_load(move |webview, payload| {
            let url = payload.url().to_string();
            *app_for_load
                .state::<AppState>()
                .ws_browser_url
                .lock()
                .unwrap() = url.clone();
            match payload.event() {
                PageLoadEvent::Started => {
                    emit_browser_loaded(&app_for_load, &url, "", "started");
                }
                PageLoadEvent::Finished => {
                    // `Webview` exposes no title getter in this Tauri version, so read
                    // `document.title` once the page settled and emit it with `finished`.
                    let app_for_cb = app_for_load.clone();
                    let url_for_cb = url.clone();
                    let _ = webview.eval_with_callback("document.title", move |raw| {
                        let title = serde_json::from_str::<String>(&raw)
                            .unwrap_or_else(|_| raw.trim_matches('"').to_string());
                        emit_browser_loaded(&app_for_cb, &url_for_cb, &title, "finished");
                    });
                }
            }
        })
        .on_document_title_changed(move |_webview, title| {
            // Document title updates (including SPA route changes) are pushed to
            // the frontend as `finished` so the workspace tab label stays in sync.
            let url = app_for_title
                .state::<AppState>()
                .ws_browser_url
                .lock()
                .unwrap()
                .clone();
            emit_browser_loaded(&app_for_title, &url, &title, "finished");
        });
    window
        .add_child(
            builder,
            tauri::LogicalPosition::new(x, y),
            tauri::LogicalSize::new(w, h),
        )
        .map_err(|e| e.to_string())?;
    Ok(())
}

/// Reposition / resize the workspace browser webview (no-op when not created).
#[tauri::command]
fn browser_set_bounds(app: tauri::AppHandle, x: f64, y: f64, w: f64, h: f64) -> Result<(), String> {
    if let Some(wv) = app.get_webview(WS_BROWSER_LABEL) {
        let _ = wv.set_position(tauri::LogicalPosition::new(x, y));
        let _ = wv.set_size(tauri::LogicalSize::new(w, h));
    }
    Ok(())
}

/// Navigate the workspace browser webview to a URL (no-op when not created).
#[tauri::command]
fn browser_navigate(app: tauri::AppHandle, url: String) -> Result<(), String> {
    let parsed = url::Url::parse(&url).map_err(|e| e.to_string())?;
    if let Some(wv) = app.get_webview(WS_BROWSER_LABEL) {
        wv.navigate(parsed).map_err(|e| e.to_string())?;
    }
    Ok(())
}

/// Evaluate JS in the workspace browser webview and return the raw result text
/// (Tauri's eval callback hands back JSON text). Used by the frontend relay
/// (`nativeBrowserBridge`) so Agent browser tools can drive the real WKWebView tab.
#[tauri::command]
async fn browser_eval(app: tauri::AppHandle, script: String) -> Result<String, String> {
    let (tx, mut rx) = tauri::async_runtime::channel::<String>(1);
    {
        let wv = app
            .get_webview(WS_BROWSER_LABEL)
            .ok_or_else(|| "workspace browser webview is not open".to_string())?;
        wv.eval_with_callback(script, move |raw| {
            let _ = tx.try_send(raw);
        })
        .map_err(|e| e.to_string())?;
    }
    match rx.recv().await {
        Some(raw) => Ok(raw),
        None => Err("browser webview closed before eval returned".to_string()),
    }
}

/// Close the workspace browser webview. Idempotent: safe to call repeatedly or
/// when the webview was never created.
#[tauri::command]
fn browser_close(app: tauri::AppHandle) -> Result<(), String> {
    if let Some(wv) = app.get_webview(WS_BROWSER_LABEL) {
        let _ = wv.close();
    }
    Ok(())
}

/// Open an http(s) URL in the user's default system browser.
#[tauri::command]
fn open_external_url(url: String) -> Result<(), String> {
    if !url.starts_with("http://") && !url.starts_with("https://") {
        return Err("unsupported url scheme".to_string());
    }
    #[cfg(target_os = "macos")]
    let mut cmd = std::process::Command::new("open");
    #[cfg(target_os = "windows")]
    let mut cmd = {
        let mut c = std::process::Command::new("cmd");
        c.args(["/C", "start", ""]);
        c
    };
    #[cfg(all(not(target_os = "macos"), not(target_os = "windows")))]
    let mut cmd = std::process::Command::new("xdg-open");
    cmd.arg(&url)
        .spawn()
        .map(|_| ())
        .map_err(|e| format!("failed to open browser: {e}"))
}

/// Spawn the backend. Tries, in order:
///   1. the bundled `entelechy-backend` sidecar (production build),
///   2. the system `entelechy serve` command (dev with an installed package),
///   3. `python3 -m uvicorn ...` (dev fallback).
fn spawn_backend(app: &tauri::AppHandle) -> Option<CommandChild> {
    let port = std::env::var("ENTELECHY_PORT").unwrap_or_else(|_| BACKEND_PORT.to_string());
    // Remote mode (P2-2) can opt the backend out of loopback-only binding.
    // Default stays 127.0.0.1 (safe). Only honour an explicit opt-in.
    let bind_host = std::env::var("ENTELECHY_BIND_HOST").unwrap_or_else(|_| "127.0.0.1".to_string());

    // Background daemon (P0-3): if a backend is already listening, the window
    // is only a frontend and must never spawn/kill it. When launchd owns it but
    // the process is between restarts, kickstart the job instead of spawning a
    // competing non-daemon sidecar.
    if port_is_alive(&port) {
        return None;
    }
    if daemon_installed() && kickstart_daemon(&port) {
        return None;
    }

    // `--supervisor-pid` lets the backend kill itself if this shell is SIGKILLed
    // and therefore never gets the chance to reap it.
    let supervisor_pid = std::process::id().to_string();

    // 1) bundled onedir backend (Tauri resource: <resources>/backend/entelechy-backend).
    // onedir starts much faster than onefile because nothing is extracted on
    // each launch. Also allow an explicit override for tests/dev.
    let backend_exe = if cfg!(windows) { "entelechy-backend.exe" } else { "entelechy-backend" };
    let mut candidates: Vec<std::path::PathBuf> = Vec::new();
    if let Ok(p) = std::env::var("ENTELECHY_BACKEND_BIN") {
        if !p.trim().is_empty() {
            candidates.push(std::path::PathBuf::from(p));
        }
    }
    if let Ok(res) = app.path().resource_dir() {
        candidates.push(res.join("backend").join(backend_exe));
        candidates.push(res.join(backend_exe));
    }
    if let Ok(exe) = std::env::current_exe() {
        if let Some(dir) = exe.parent() {
            candidates.push(dir.join("../Resources/backend").join(backend_exe));
            candidates.push(dir.join(backend_exe));
        }
    }
    for candidate in candidates {
        if !candidate.is_file() {
            continue;
        }
        let candidate_str = candidate.to_string_lossy().to_string();
        if let Ok((_, child)) = app
            .shell()
            .command(candidate_str)
            .args([
                "--port",
                &port,
                "--host",
                &bind_host,
                "--supervisor-pid",
                &supervisor_pid,
            ])
            .spawn()
        {
            return Some(child);
        }
    }

    // 2) legacy bundled sidecar (present only in older onefile bundles).
    if let Ok(cmd) = app.shell().sidecar("entelechy-backend") {
        if let Ok((_, child)) = cmd
            .args([
                "--port",
                &port,
                "--host",
                &bind_host,
                "--supervisor-pid",
                &supervisor_pid,
            ])
            .spawn()
        {
            return Some(child);
        }
    }
    // 2) system `entelechy serve`
    if let Ok((_, child)) = app
        .shell()
        .command("entelechy")
        .args(["serve", "--port", &port, "--host", &bind_host])
        .spawn()
    {
        return Some(child);
    }
    // 3) python uvicorn factory
    if let Ok((_, child)) = app
        .shell()
        .command("python3")
        .args([
            "-m",
            "uvicorn",
            "entelechy.api_server:create_app",
            "--factory",
            "--port",
            &port,
        ])
        .spawn()
    {
        return Some(child);
    }
    None
}

/// Terminate the backend child process, if any.
///
/// Called from every exit path (tray "quit", window close, `RunEvent::Exit`)
/// so the app never leaves an orphaned `entelechy-backend` behind. The child
/// handle is *taken* out of the state, which makes repeated calls harmless.
fn shutdown_backend(app: &tauri::AppHandle) {
    if let Some(state) = app.try_state::<AppState>() {
        let child = state.backend.lock().unwrap().take();
        if let Some(c) = child {
            let _ = c.kill();
        }
    }
}

/// Returns true once something is listening on 127.0.0.1:`port`.
///
/// Generous timeout (1.2s instead of 300ms): when the desktop app is in the
/// background / screen is locked macOS App Nap can delay this thread's wakeup,
/// and a too-tight timeout made the watchdog falsely declare the daemon dead
/// and `launchctl kickstart -k` a healthy backend.
fn port_is_alive(port: &str) -> bool {
    let addr = format!("127.0.0.1:{port}");
    match addr.parse::<std::net::SocketAddr>() {
        Ok(a) => std::net::TcpStream::connect_timeout(&a, Duration::from_millis(1200)).is_ok(),
        Err(_) => false,
    }
}

/// Block until the backend port is open or we time out.
fn wait_for_backend(port: &str, timeout_secs: u64) -> bool {
    let start = Instant::now();
    loop {
        if port_is_alive(port) {
            return true;
        }
        if start.elapsed().as_secs() > timeout_secs {
            return false;
        }
        std::thread::sleep(Duration::from_millis(300));
    }
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let state = AppState {
        backend: Mutex::new(None),
        backend_url: Mutex::new(String::new()),
        browser: Mutex::new(None),
        ws_browser_url: Mutex::new(String::new()),
    };

    tauri::Builder::default()
        .plugin(tauri_plugin_shell::init())
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_updater::Builder::new().build())
        // Single-instance: launching the app a second time (Dock click, `open`,
        // Finder double-click) focuses the existing window instead of spawning a
        // duplicate instance — which used to show a second tray icon.
        .plugin(tauri_plugin_single_instance::init(|app, _args, _cwd| {
            if let Some(w) = app.get_webview_window("main") {
                let _ = w.show();
                let _ = w.set_focus();
            }
        }))
        .plugin(
            tauri_plugin_global_shortcut::Builder::new()
                .with_handler(|app, shortcut, _event| {
                    if let Ok(target) = Shortcut::from_str("CmdOrCtrl+K") {
                        if &target == shortcut {
                            if let Some(w) = app.get_webview_window("main") {
                                if w.is_visible().unwrap_or(false) {
                                    let _ = w.hide();
                                } else {
                                    let _ = w.show();
                                    let _ = w.set_focus();
                                }
                            }
                        }
                    }
                })
                .build(),
        )
        .manage(state)
        .invoke_handler(tauri::generate_handler![
            get_backend_url,
            get_app_version,
            check_native_update,
            install_native_update,
            set_tray_status,
            open_browser,
            set_browser_bounds,
            navigate_browser,
            browser_nav,
            close_browser,
            browser_open,
            browser_set_bounds,
            browser_navigate,
            browser_eval,
            browser_close,
            open_external_url
        ])
        .setup(|app| {
            let apph = app.handle().clone();
            let port =
                std::env::var("ENTELECHY_PORT").unwrap_or_else(|_| BACKEND_PORT.to_string());

            // --- launch backend ---
            let child = spawn_backend(&apph);
            if child.is_none() {
                let _ = apph.emit(
                    "backend-error",
                    "无法启动后端：未找到 entelechy-backend，请重新安装应用",
                );
            }
            *apph.state::<AppState>().backend.lock().unwrap() = child;

            // --- wait, then notify the frontend ---
            let apph2 = apph.clone();
            let port2 = port.clone();
            tauri::async_runtime::spawn(async move {
                let base = format!("http://127.0.0.1:{port2}");
                let ready = wait_for_backend(&port2, 60);
                if ready {
                    *apph2.state::<AppState>().backend_url.lock().unwrap() = base.clone();
                    let _ = apph2.emit("backend-ready", base);
                } else {
                    let _ = apph2.emit("backend-error", "后端启动超时，请检查 Python 环境");
                }
            });

            // --- crash-restart watchdog ---
            // Also re-announces backend recovery (`backend-ready`) and emits a
            // lightweight `backend-heartbeat` so the frontend native-browser
            // relay can re-establish its long-poll even when macOS suspends
            // JS timers for an occluded/locked window.
            let apph3 = apph.clone();
            let port3 = port.clone();
            tauri::async_runtime::spawn(async move {
                let mut backend_down = false;
                let mut misses: u32 = 0;
                let mut last_heartbeat = Instant::now();
                loop {
                    std::thread::sleep(Duration::from_secs(5));
                    let alive = port_is_alive(&port3);
                    if !alive {
                        // Require two consecutive failed probes before treating
                        // the backend as dead (avoids killing a healthy daemon
                        // on a single App Nap-delayed probe).
                        misses += 1;
                        if misses < 2 {
                            continue;
                        }
                        backend_down = true;
                        let new_child = spawn_backend(&apph3);
                        let restarted = new_child.is_some();
                        *apph3.state::<AppState>().backend.lock().unwrap() = new_child;
                        if restarted {
                            backend_down = false;
                            misses = 0;
                            last_heartbeat = Instant::now();
                            let _ = apph3.emit(
                                "backend-ready",
                                format!("http://127.0.0.1:{port3}"),
                            );
                        }
                    } else {
                        misses = 0;
                        if backend_down {
                            backend_down = false;
                            last_heartbeat = Instant::now();
                            let _ = apph3.emit(
                                "backend-ready",
                                format!("http://127.0.0.1:{port3}"),
                            );
                        } else if last_heartbeat.elapsed() >= Duration::from_secs(15) {
                            last_heartbeat = Instant::now();
                            let _ = apph3.emit("backend-heartbeat", ());
                        }
                    }
                }
            });

            // --- system tray ---
            use tauri::menu::{Menu, MenuItem};
            use tauri::tray::TrayIconBuilder;
            let show = MenuItem::with_id(app, "show", "显示窗口", true, None::<&str>).unwrap();
            let hide = MenuItem::with_id(app, "hide", "隐藏窗口", true, None::<&str>).unwrap();
            let quit = MenuItem::with_id(app, "quit", "退出 Entelechy", true, None::<&str>).unwrap();
            let menu = Menu::with_items(app, &[&show, &hide, &quit]).unwrap();
            let _tray = TrayIconBuilder::with_id("entelechy-tray")
                // Dedicated monochrome template icon (black + alpha, transparent
                // background) instead of the full-color app logo, which shrank to
                // 16px looked blurry and wrong. icon_as_template lets macOS auto
                // invert it for light/dark menu bars.
                .icon(
                    tauri::image::Image::from_bytes(include_bytes!(
                        "../icons/tray-icon-32.png"
                    ))
                    .unwrap(),
                )
                .icon_as_template(true)
                .tooltip("Entelechy")
                .menu(&menu)
                .on_menu_event(|app, event| match event.id().as_ref() {
                    "show" => {
                        if let Some(w) = app.get_webview_window("main") {
                            let _ = w.show();
                            let _ = w.set_focus();
                        }
                    }
                    "hide" => {
                        if let Some(w) = app.get_webview_window("main") {
                            let _ = w.hide();
                        }
                    }
                    // Go through Tauri's exit path so RunEvent::Exit fires and
                    // the backend child is reclaimed (std::process::exit would
                    // skip cleanup and orphan the sidecar).
                    "quit" => {
                        shutdown_backend(app);
                        app.exit(0);
                    }
                    _ => {}
                })
                .build(app);

            // --- global shortcut: Cmd/Ctrl+K toggles the window (handler in plugin builder) ---
            let _ = apph.global_shortcut().register("CmdOrCtrl+K");

            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("error while building Entelechy desktop client")
        .run(|app, event| match event {
            // Fired when the last window closes or the app is asked to quit.
            tauri::RunEvent::ExitRequested { .. } => shutdown_backend(app),
            tauri::RunEvent::Exit => shutdown_backend(app),
            _ => {}
        });
}
