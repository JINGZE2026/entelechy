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

const BACKEND_PORT: &str = "18755";

struct AppState {
    /// Handle to the running backend child process (None when not started).
    backend: Mutex<Option<CommandChild>>,
    /// Base URL the frontend should talk to (set once the backend is reachable).
    backend_url: Mutex<String>,
    /// Embedded browser webview (a real WKWebView/WebView child of the main window).
    browser: Mutex<Option<tauri::Webview>>,
}

#[tauri::command]
fn get_backend_url(state: tauri::State<AppState>) -> String {
    state.backend_url.lock().unwrap().clone()
}

#[tauri::command]
fn get_app_version() -> String {
    env!("CARGO_PKG_VERSION").to_string()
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
    let state = app.state::<AppState>();
    let guard = state.browser.lock().unwrap();
    if let Some(wv) = guard.as_ref() {
        let script = match action.as_str() {
            "back" => "history.back()",
            "forward" => "history.forward()",
            _ => "location.reload()",
        };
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
fn port_is_alive(port: &str) -> bool {
    let addr = format!("127.0.0.1:{port}");
    match addr.parse::<std::net::SocketAddr>() {
        Ok(a) => std::net::TcpStream::connect_timeout(&a, Duration::from_millis(300)).is_ok(),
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
    };

    tauri::Builder::default()
        .plugin(tauri_plugin_shell::init())
        .plugin(tauri_plugin_dialog::init())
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
            set_tray_status,
            open_browser,
            set_browser_bounds,
            navigate_browser,
            browser_nav,
            close_browser,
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
            let apph3 = apph.clone();
            let port3 = port.clone();
            tauri::async_runtime::spawn(async move {
                loop {
                    std::thread::sleep(Duration::from_secs(10));
                    if !port_is_alive(&port3) {
                        let new_child = spawn_backend(&apph3);
                        let ok = new_child.is_some();
                        *apph3.state::<AppState>().backend.lock().unwrap() = new_child;
                        if ok {
                            let _ = apph3.emit(
                                "backend-ready",
                                format!("http://127.0.0.1:{port3}"),
                            );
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
