// Prevents an additional console window on Windows in release builds.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

fn main() {
    // The bundled Python backend runs on the loopback (127.0.0.1). On macOS the
    // WebView (WKWebView) inherits the *system* HTTP proxy, so if the user runs
    // Clash / Surge / Charles / a corporate proxy, every `fetch()` to
    // http://127.0.0.1:<port> gets routed through that proxy and fails — which
    // surfaces in the UI as "backend not connected" even though the backend is
    // up. Declaring the loopback as a proxy exception makes the WebView reach
    // the backend directly. Note: httpx cannot parse bare IPv6 in NO_PROXY, so
    // we only use hostnames and IPv4 loopback here.
    std::env::set_var("no_proxy", "localhost,127.0.0.1");
    std::env::set_var("NO_PROXY", "localhost,127.0.0.1");

    entelechy_desktop_lib::run()
}
