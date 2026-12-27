import { getApiBase, isTauri } from "../api";
import { logIgnored } from "./log";

/**
 * P1-4 前端中继：把后端 Agent 的浏览器工具调用转发到桌面端真正的 WKWebView
 * 「网页」标签（可见、带登录态），而不是只能操作 headless Chromium。
 *
 * 链路：
 *   Python 工具 → 进程级命令队列 → GET /browser/native/next（长轮询）
 *   → 本模块执行 open/navigate/eval/close → POST /browser/native/result
 *
 * 约定：eval 脚本统一返回 JSON.stringify(对象) 字符串；Rust `browser_eval`
 * 回传的是 Tauri eval 结果的 JSON 文本，因此这里解析两次得到结构化对象。
 */

const POLL_WAIT_SECONDS = 20;
const POLL_RETRY_MS = 1500;
const LOAD_TIMEOUT_MS = 25000;
const LOAD_GRACE_MS = 1200;
const EVAL_TIMEOUT_MS = 15000;
const CONTROLLER_TIMEOUT_MS = 4000;

/** 当前激活网页标签暴露给中继的控制句柄（由 BrowserTab 注册）。 */
export interface NativeBrowserController {
  tabId: string;
  navigate: (url: string) => void;
  currentUrl: () => string;
}

/** 工作区宿主能力（由 App 注册）：确保网页标签存在 / 激活 / 关闭。 */
export interface NativeBrowserHost {
  ensureBrowserTab: (url: string) => { created: boolean };
  activateExistingBrowserTab: () => boolean;
  closeBrowserTabs: () => void;
}

export interface RelayOp {
  id: string;
  op: string;
  args?: Record<string, unknown>;
}

export interface OpOutcome {
  ok: boolean;
  result?: unknown;
  error?: string;
}

interface LoadedPayload {
  url?: string;
  title?: string;
  phase?: string;
}

export interface LoadWaiter {
  promise: Promise<LoadedPayload | null>;
  cancel: () => void;
}

export interface NativeBridgeRuntime {
  host: NativeBrowserHost | null;
  controller: NativeBrowserController | null;
  waitForController: (timeoutMs?: number) => Promise<NativeBrowserController | null>;
  evalJson: (script: string, timeoutMs?: number) => Promise<unknown>;
  waitForLoad: (url: string, timeoutMs?: number) => LoadWaiter;
}

let host: NativeBrowserHost | null = null;
let controller: NativeBrowserController | null = null;

export function setNativeBrowserHost(next: NativeBrowserHost | null): void {
  host = next;
}

export function registerNativeController(next: NativeBrowserController | null): void {
  controller = next;
}

/** 仅测试用：清空宿主与控制句柄。 */
export function __resetNativeBridgeForTest(): void {
  host = null;
  controller = null;
}

/** 与 Python 侧 js_page_extract 对齐：读取当前页面的 title/url/正文/链接。 */
export const PAGE_EXTRACT_JS = `(() => {
  const norm = (s) => String(s || '').replace(/\\s+/g, ' ').trim();
  const raw = document.body ? (document.body.innerText || document.body.textContent || '') : '';
  const links = Array.from(document.querySelectorAll('a[href]')).slice(0, 200)
    .map((a) => a.href || a.getAttribute('href') || '').filter(Boolean);
  return JSON.stringify({
    url: location.href,
    title: document.title || '',
    text: norm(raw).slice(0, 20000),
    links: links.slice(0, 100),
    html_length: document.documentElement ? document.documentElement.outerHTML.length : 0
  });
})()`;

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function withTimeout<T>(task: Promise<T>, ms: number, message: string): Promise<T> {
  return new Promise<T>((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error(message)), ms);
    task.then(
      (value) => {
        clearTimeout(timer);
        resolve(value);
      },
      (err) => {
        clearTimeout(timer);
        reject(err);
      }
    );
  });
}

/** 归一化地址用于「加载完成」匹配：忽略末尾斜杠与 hash，只比较 origin+pathname。 */
export function normalizeUrlForCompare(raw: string): string {
  const value = (raw || "").trim();
  if (!value) return "";
  try {
    const parsed = new URL(value);
    return `${parsed.origin}${parsed.pathname.replace(/\/+$/, "")}`.toLowerCase();
  } catch {
    return value.replace(/\/+$/, "").toLowerCase();
  }
}

/**
 * 解析 Rust `browser_eval` 回传的原始文本：Tauri 回调给的是 eval 结果的
 * JSON 文本；脚本本身返回 JSON.stringify(对象)，所以最多解析两层。
 */
export function parseEvalRaw(raw: unknown): unknown {
  let value: unknown = raw;
  for (let i = 0; i < 2 && typeof value === "string"; i += 1) {
    try {
      value = JSON.parse(value);
    } catch {
      break;
    }
  }
  return value;
}

/** 监听 `browser-loaded`：等待目标地址加载完成（重定向时宽限一小段时间兜底）。 */
export function waitForBrowserLoad(targetUrl: string, timeoutMs = LOAD_TIMEOUT_MS): LoadWaiter {
  let settled = false;
  let fallback: LoadedPayload | null = null;
  let unlisten: (() => void) | null = null;
  let graceTimer: ReturnType<typeof setTimeout> | null = null;
  let timer: ReturnType<typeof setTimeout> | null = null;
  let finish!: (value: LoadedPayload | null) => void;
  const promise = new Promise<LoadedPayload | null>((resolve) => {
    finish = (value) => {
      if (settled) return;
      settled = true;
      if (timer) clearTimeout(timer);
      if (graceTimer) clearTimeout(graceTimer);
      try {
        unlisten?.();
      } catch (err) {
        logIgnored("native_browser_unlisten", err);
      }
      resolve(value);
    };
  });
  timer = setTimeout(() => finish(fallback), timeoutMs);
  const target = normalizeUrlForCompare(targetUrl);
  void (async () => {
    try {
      const { listen } = await import("@tauri-apps/api/event");
      const off = await listen<LoadedPayload>("browser-loaded", (event) => {
        const payload = event.payload || {};
        if (payload.phase !== "finished") return;
        fallback = payload;
        if (!target || normalizeUrlForCompare(payload.url || "") === target) {
          finish(payload);
          return;
        }
        // 地址被重定向或仍在过渡：给一小段宽限，避免错过随后匹配的 finished。
        if (!graceTimer) graceTimer = setTimeout(() => finish(fallback), LOAD_GRACE_MS);
      });
      if (settled) off();
      else unlisten = off;
    } catch (err) {
      logIgnored("native_browser_listen", err);
    }
  })();
  return { promise, cancel: () => finish(null) };
}

/** 调用 Rust `browser_eval` 并在 WKWebView 里执行脚本，返回解析后的结果。 */
export async function evalJsonInWebview(script: string, timeoutMs = EVAL_TIMEOUT_MS): Promise<unknown> {
  const { invoke } = await import("@tauri-apps/api/core");
  const raw = await withTimeout(
    invoke<string>("browser_eval", { script }),
    timeoutMs,
    "浏览器脚本执行超时"
  );
  return parseEvalRaw(raw);
}

async function waitForControllerImpl(timeoutMs = CONTROLLER_TIMEOUT_MS): Promise<NativeBrowserController | null> {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    if (controller) return controller;
    await sleep(50);
  }
  return controller;
}

function currentRuntime(): NativeBridgeRuntime {
  return {
    host,
    controller,
    waitForController: waitForControllerImpl,
    evalJson: evalJsonInWebview,
    waitForLoad: waitForBrowserLoad,
  };
}

async function opNavigate(url: string, rt: NativeBridgeRuntime): Promise<OpOutcome> {
  if (!url.trim()) return { ok: false, error: "缺少目标网址" };
  if (!rt.host) return { ok: false, error: "桌面宿主未就绪" };
  const waiter = rt.waitForLoad(url);
  const ensured = rt.host.ensureBrowserTab(url);
  if (!ensured.created) {
    const ctrl = rt.controller || (await rt.waitForController());
    if (!ctrl) {
      waiter.cancel();
      return { ok: false, error: "网页标签未就绪" };
    }
    ctrl.navigate(url);
  } else {
    // 新建网页标签由 BrowserTab 自己加载 initialUrl，这里只等它挂载完成。
    const ctrl = rt.controller || (await rt.waitForController());
    if (!ctrl) {
      waiter.cancel();
      return { ok: false, error: "网页标签未就绪" };
    }
  }
  await waiter.promise;
  const page = await rt.evalJson(PAGE_EXTRACT_JS, 20000);
  if (!page || typeof page !== "object") return { ok: false, error: "页面内容读取失败" };
  const data = page as Record<string, unknown>;
  if (data.error) return { ok: false, error: String(data.error) };
  return {
    ok: true,
    result: {
      url: String(data.url || url),
      title: String(data.title || ""),
      text: String(data.text || ""),
      links: Array.isArray(data.links) ? data.links.map(String) : [],
      html_length: Number(data.html_length || 0),
    },
  };
}

async function opEval(script: string, rt: NativeBridgeRuntime): Promise<OpOutcome> {
  if (!script.trim()) return { ok: false, error: "缺少要执行的脚本" };
  const hadController = Boolean(rt.controller);
  let ctrl = rt.controller;
  if (!ctrl) {
    if (!rt.host?.activateExistingBrowserTab()) {
      return { ok: false, error: "没有打开的网页标签，请先调用 browser_navigate 打开网页" };
    }
    ctrl = await rt.waitForController(2500);
  }
  if (!ctrl) return { ok: false, error: "网页标签尚未就绪" };
  // 刚激活的标签可能还在创建原生 webview：短重试几次再判定失败。
  const attempts = hadController ? 1 : 12;
  let lastErr: unknown = null;
  for (let i = 0; i < attempts; i += 1) {
    try {
      const value = await rt.evalJson(script);
      return { ok: true, result: value };
    } catch (err) {
      lastErr = err;
      if (i + 1 < attempts) await sleep(250);
    }
  }
  throw lastErr;
}

/** 执行一条中继命令；runtime 可注入假实现便于单测。 */
export async function executeNativeOp(
  op: RelayOp,
  runtime?: Partial<NativeBridgeRuntime>
): Promise<OpOutcome> {
  const rt: NativeBridgeRuntime = { ...currentRuntime(), ...(runtime || {}) };
  try {
    const args = (op.args || {}) as Record<string, unknown>;
    switch (op.op) {
      case "navigate":
        return await opNavigate(String(args.url || ""), rt);
      case "eval":
        return await opEval(String(args.script || ""), rt);
      case "close":
        rt.host?.closeBrowserTabs();
        return { ok: true, result: { closed: true } };
      default:
        return { ok: false, error: `未知的浏览器中继操作：${op.op}` };
    }
  } catch (err) {
    const message = err && typeof err === "object" && "message" in err ? String((err as Error).message) : String(err);
    return { ok: false, error: message };
  }
}

async function reportResult(id: string, outcome: OpOutcome): Promise<void> {
  try {
    await fetch(`${getApiBase()}/browser/native/result`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        id,
        ok: outcome.ok,
        result: outcome.result ?? null,
        error: outcome.error || "",
      }),
    });
  } catch (err) {
    logIgnored("native_browser_result", err);
  }
}

/**
 * 启动前端中继轮询（仅桌面端）。返回停止函数。
 * 后端不可达时安静退避重试；命令执行结果通过 POST 回传。
 */
export function startNativeBrowserBridge(): () => void {
  if (typeof window === "undefined" || !isTauri()) return () => undefined;
  let stopped = false;
  const abort = new AbortController();
  // 重试等待：正常情况等定时器；macOS 对隐藏/锁屏窗口会挂起 JS 定时器，
  // 因此同时监听 Rust 的 backend-ready / backend-heartbeat 事件立即唤醒重试。
  let nudge: (() => void) | null = null;
  const waitRetry = (ms: number) =>
    new Promise<void>((resolve) => {
      let done = false;
      const finish = () => {
        if (done) return;
        done = true;
        clearTimeout(timer);
        if (nudge === finish) nudge = null;
        resolve();
      };
      const timer = setTimeout(finish, ms);
      nudge = finish;
    });
  void (async () => {
    try {
      const { listen } = await import("@tauri-apps/api/event");
      const wake = () => nudge?.();
      await listen("backend-ready", wake);
      await listen("backend-heartbeat", wake);
    } catch (err) {
      logIgnored("native_browser_backend_events", err);
    }
  })();
  const run = async () => {
    while (!stopped) {
      let response: Response;
      try {
        response = await fetch(`${getApiBase()}/browser/native/next?wait=${POLL_WAIT_SECONDS}`, {
          headers: { Accept: "application/json" },
          signal: abort.signal,
        });
      } catch (err) {
        if (stopped || abort.signal.aborted) return;
        logIgnored("native_browser_poll", err);
        await waitRetry(POLL_RETRY_MS);
        continue;
      }
      if (!response.ok) {
        // 403（非本机）/ 404（旧后端）不必高频重试
        await waitRetry(response.status === 403 || response.status === 404 ? 5000 : POLL_RETRY_MS);
        continue;
      }
      let data: { op?: RelayOp | null } | null = null;
      try {
        data = (await response.json()) as { op?: RelayOp | null };
      } catch (err) {
        logIgnored("native_browser_parse", err);
        continue;
      }
      const op = data?.op;
      if (!op || typeof op !== "object" || !op.id || !op.op) continue;
      const outcome = await executeNativeOp(op);
      await reportResult(String(op.id), outcome);
    }
  };
  void run();
  return () => {
    stopped = true;
    abort.abort();
  };
}
