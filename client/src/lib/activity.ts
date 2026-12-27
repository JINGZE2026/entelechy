// Execution-stream model: turns raw ReAct steps into a quiet, human-readable
// activity list (narrative → phase groups → single-line rows with opt-in detail).
import { t, tf, type StringKey } from "../i18n/strings";
import type { TaskPhase, Turn, TurnPlan } from "../types";

export type ActivityStatus = "run" | "ok" | "err" | "pending";

export type ToolCategory = "search" | "browse" | "files" | "docs" | "code" | "memory" | "exec" | "computer" | "misc";

export type ActivityRow = {
  id: string;
  kind: "tool" | "thought" | "observation" | "error" | "approval";
  tool?: string;
  icon: string;
  /** Human verb phrase shown on the single line ("搜索「…」，参考 6 篇资料"). */
  label: string;
  status: ActivityStatus;
  meta?: string;
  args?: Record<string, unknown> | null;
  result?: string | null;
  cached?: boolean;
  detailKind?: "generic" | "code" | "browser" | "media" | "document" | "computer";
  requestId?: string;
  phase?: TaskPhase;
  at?: string;
};

export type ActivityGroup = {
  id: string;
  title: string;
  icon: string;
  status: ActivityStatus;
  rows: ActivityRow[];
  done: number;
  total: number;
};

export type ActivityModel = {
  groups: ActivityGroup[];
  current?: ActivityRow;
};

// ---------------------------------------------------------------------------
// Narrative
// ---------------------------------------------------------------------------

/** Immediate, deterministic plan sentence so the run never starts silent. */
export function initialNarrative(task: string): string {
  const s = (task || "").toLowerCase();
  if (/ppt|幻灯片|演示|slide|keynote|docx|word|文档/.test(s)) return t("act.narrative.doc");
  if (/报告|研究|调研|分析|research|report|survey/.test(s)) return t("act.narrative.research");
  if (/代码|bug|修复|重构|测试|code|refactor|pr\b/.test(s)) return t("act.narrative.code");
  if (/数据|表格|excel|csv|统计|data/.test(s)) return t("act.narrative.data");
  return t("act.narrative.generic");
}

/** Concrete plan sentence derived from structured milestones. */
export function narrativeFromPlan(plan?: TurnPlan | null): string {
  const titles = (plan?.milestones || []).map((m) => (m.title || "").trim()).filter(Boolean);
  if (titles.length === 0) return (plan?.goal || "").trim();
  if (titles.length === 1) return titles[0];
  if (titles.length === 2) return tf("act.narrative.plan2", { m1: titles[0], m2: titles[1] });
  if (titles.length === 3) return tf("act.narrative.plan3", { m1: titles[0], m2: titles[1], m3: titles[2] });
  return tf("act.narrative.planN", { steps: titles.join(" → ") });
}

export function turnNarrative(turn?: Turn | null): string {
  if (!turn) return "";
  return (turn.narrative || "").trim() || narrativeFromPlan(turn.plan);
}

// ---------------------------------------------------------------------------
// Tool humanisation
// ---------------------------------------------------------------------------

function str(value: unknown): string {
  return typeof value === "string" ? value.trim() : "";
}

function pick(args: Record<string, unknown> | null | undefined, keys: string[]): string {
  if (!args) return "";
  for (const key of keys) {
    const v = str(args[key]);
    if (v) return v;
  }
  return "";
}

function short(text: string, max = 46): string {
  const clean = text.replace(/\s+/g, " ").trim();
  return clean.length > max ? `${clean.slice(0, max - 1)}…` : clean;
}

function hostOf(url: string): string {
  if (!url) return "";
  try {
    return new URL(url).host;
  } catch {
    const m = /^[a-z]+:\/\/([^/]+)/i.exec(url);
    return m?.[1] || short(url, 32);
  }
}

function basename(path: string): string {
  if (!path) return "";
  const parts = path.split(/[\\/]/).filter(Boolean);
  return parts[parts.length - 1] || path;
}

function parseJson(text?: string | null): unknown {
  if (!text) return null;
  const trimmed = text.trim();
  if (!trimmed.startsWith("{") && !trimmed.startsWith("[")) return null;
  try {
    return JSON.parse(trimmed);
  } catch {
    return null;
  }
}

function humanError(raw: string): string {
  const s = String(raw || "");
  if (/\b404\b/.test(s)) return t("act.meta.http404");
  if (/\b403\b/.test(s)) return t("act.meta.http403");
  if (/\b429\b/.test(s)) return t("act.meta.http429");
  if (/timeout|timed out|超时/i.test(s)) return t("act.meta.timeout");
  return short(s.replace(/^(error|失败|exception)[:：]\s*/i, ""), 46);
}

export function isComputerTool(name: string): boolean {
  const n = (name || "").toLowerCase();
  return (
    n === "screen_capture" ||
    n === "computer_use_status" ||
    n === "app_activate" ||
    n === "window_list" ||
    n === "ui_inspect" ||
    n === "ui_action" ||
    n.startsWith("mouse_") ||
    n.startsWith("keyboard_")
  );
}

function toolCategory(name: string): ToolCategory {
  const n = (name || "").toLowerCase();
  if (isComputerTool(n)) return "computer";
  if (/web_search|search|research/.test(n)) return "search";
  if (/web_fetch|http|fetch|browser_|open_url|read_url/.test(n)) return "browse";
  if (/make_pptx|make_docx|make_xlsx|make_html|document|run_python_analysis|run_stata_analysis|video_generate|model3d/.test(n)) return "docs";
  if (/code_session|exec|terminal|shell|bash|run_command|apply_patch/.test(n)) return "code";
  if (/file|read_|write_|list_dir|directory|delete_|edit_/.test(n)) return "files";
  if (/memory|episode|recall/.test(n)) return "memory";
  return "misc";
}

const CATEGORY_ICON: Record<ToolCategory, string> = {
  search: "search",
  browse: "globe",
  files: "book",
  docs: "slide",
  code: "terminal",
  memory: "db",
  exec: "terminal",
  computer: "desktop",
  misc: "tool",
};

function humanTool(tool: string, args: Record<string, unknown> | null | undefined): { label: string; icon: string; category: ToolCategory; detailKind: ActivityRow["detailKind"] } {
  const name = (tool || "tool").toLowerCase();
  const category = toolCategory(name);
  const icon = CATEGORY_ICON[category] || "tool";
  const q = pick(args, ["query", "q", "keywords", "keyword"]);
  const url = pick(args, ["url", "href", "link"]);
  const path = pick(args, ["path", "file_path", "file", "filename", "target"]);
  const cmd = pick(args, ["command", "cmd", "script"]);
  const skillName = pick(args, ["name", "skill", "skill_name"]);
  const file = basename(path) || path;

  // code-session tools
  if (name.startsWith("code_session_")) {
    const action = name.replace("code_session_", "");
    const map: Record<string, StringKey> = {
      create: "act.row.codeCreate",
      run: "act.row.codeRun",
      verify: "act.row.codeVerify",
      commit: "act.row.codeCommit",
      pr: "act.row.codePr",
      cleanup: "act.row.codeCleanup",
      diff: "act.row.codeDiff",
      baseline: "act.row.codeBaseline",
    };
    return { label: t(map[action] || "act.row.codeRun"), icon: "code", category: "code", detailKind: "code" };
  }
  // computer use tools (macOS GUI 直操)
  if (isComputerTool(name)) {
    const spec = pick(args, ["spec"]);
    const appName = pick(args, ["app_name", "app"]);
    const computer = (label: string, icon: string) => ({
      label, icon, category: "computer" as const, detailKind: "computer" as const,
    });
    if (name === "screen_capture") return computer(t("act.row.computerScreenshot"), "image");
    if (name === "mouse_move") return computer(t("act.row.computerMove"), "desktop");
    if (name === "mouse_click") return computer(t("act.row.computerClick"), "zap");
    if (name === "mouse_drag") return computer(t("act.row.computerDrag"), "changes");
    if (name === "mouse_scroll") return computer(t("act.row.computerScroll"), "desktop");
    if (name === "keyboard_type") return computer(t("act.row.computerType"), "penLine");
    if (name === "keyboard_hotkey") {
      return computer(spec ? tf("act.row.computerHotkey", { spec: short(spec, 24) }) : t("act.row.computerHotkeyAny"), "command");
    }
    if (name === "app_activate") {
      return computer(appName ? tf("act.row.computerApp", { app: short(appName, 24) }) : t("act.row.computerAppAny"), "desktop");
    }
    if (name === "window_list") return computer(t("act.row.computerWindows"), "desktop");
    if (name === "ui_inspect") return computer(t("act.row.computerInspect"), "eye");
    if (name === "ui_action") return computer(t("act.row.computerAction"), "zap");
    return computer(t("act.row.computerStatus"), "shield");
  }
  // browser tools
  if (name.startsWith("browser_")) {
    if (name.includes("open") || name.includes("goto") || name.includes("navigate")) {
      return { label: tf("act.row.browserOpen", { url: short(hostOf(url) || url, 36) }), icon: "globe", category: "browse", detailKind: "browser" };
    }
    // browser_interact 是合并入口：按 action 细分语义
    if (name === "browser_interact") {
      const action = pick(args, ["action"]).toLowerCase();
      if (action === "snapshot") return { label: t("act.row.browserRead"), icon: "book", category: "browse", detailKind: "browser" };
      if (action === "click") return { label: t("act.row.browserClick"), icon: "zap", category: "browse", detailKind: "browser" };
      if (action === "fill" || action === "submit_form") return { label: t("act.row.browserType"), icon: "penLine", category: "browse", detailKind: "browser" };
      if (action === "wait_for_element") return { label: t("act.row.browserWait"), icon: "clock", category: "browse", detailKind: "browser" };
      return { label: t("act.row.browserAct"), icon: "globe", category: "browse", detailKind: "browser" };
    }
    if (name.includes("click")) return { label: t("act.row.browserClick"), icon: "zap", category: "browse", detailKind: "browser" };
    if (name.includes("type") || name.includes("fill")) return { label: t("act.row.browserType"), icon: "penLine", category: "browse", detailKind: "browser" };
    if (name.includes("screenshot")) return { label: t("act.row.browserScreenshot"), icon: "image", category: "browse", detailKind: "browser" };
    if (name.includes("extract") || name.includes("snapshot") || name.includes("read") || name.includes("get_text")) {
      return { label: t("act.row.browserRead"), icon: "book", category: "browse", detailKind: "browser" };
    }
    return { label: t("act.row.browserAct"), icon: "globe", category: "browse", detailKind: "browser" };
  }
  if (name === "web_search" || (category === "search" && !name.includes("file"))) {
    return { label: q ? tf("act.row.search", { query: short(q, 46) }) : t("act.row.searchGeneric"), icon: "search", category: "search", detailKind: "generic" };
  }
  if (/web_fetch|http_get|fetch_url|read_url|fetch/.test(name)) {
    const target = url ? (hostOf(url) + (() => {
      try { const u = new URL(url); return u.pathname && u.pathname !== "/" ? u.pathname : ""; } catch { return ""; }
    })()) : "";
    return { label: target ? tf("act.row.openPage", { host: short(target, 44) }) : t("act.row.openPageGeneric"), icon: "globe", category: "browse", detailKind: "generic" };
  }
  if (name === "make_pptx") return { label: file ? tf("act.row.makePptxFile", { file }) : t("act.row.makePptx"), icon: "slide", category: "docs", detailKind: "document" };
  if (name === "make_docx") return { label: file ? tf("act.row.makeDocxFile", { file }) : t("act.row.makeDocx"), icon: "doc", category: "docs", detailKind: "document" };
  if (name === "make_xlsx") return { label: file ? tf("act.row.makeXlsxFile", { file }) : t("act.row.makeXlsx"), icon: "sheet", category: "docs", detailKind: "document" };
  if (name === "make_html") return { label: file ? tf("act.row.makeHtmlFile", { file }) : t("act.row.makeHtml"), icon: "globe", category: "docs", detailKind: "document" };
  if (name === "run_python_analysis" || name === "run_stata_analysis") {
    return { label: t("act.row.analyzeData"), icon: "chart", category: "docs", detailKind: "document" };
  }
  if (name === "video_generate" || name === "model3d_generate") {
    return { label: t("act.row.mediaGenerate"), icon: "video", category: "docs", detailKind: "media" };
  }
  if (/read_file|file_read|^read$/.test(name)) return { label: path ? tf("act.row.readFile", { path: file }) : t("act.row.readFileGeneric"), icon: "book", category: "files", detailKind: "generic" };
  if (/write_file|file_write|^write$/.test(name)) return { label: path ? tf("act.row.writeFile", { path: file }) : t("act.row.writeFileGeneric"), icon: "penLine", category: "files", detailKind: "generic" };
  if (/edit_file|apply_patch|replace_in_file/.test(name)) return { label: path ? tf("act.row.editFile", { path: file }) : t("act.row.editFileGeneric"), icon: "penLine", category: "files", detailKind: "generic" };
  if (/list_dir|list_files|directory_tree|list_directory/.test(name)) return { label: path ? tf("act.row.listDir", { path: short(path, 40) }) : t("act.row.listDirGeneric"), icon: "folder", category: "files", detailKind: "generic" };
  if (/delete_file|remove_file/.test(name)) return { label: path ? tf("act.row.deleteFile", { path: file }) : t("act.row.deleteFileGeneric"), icon: "trash", category: "files", detailKind: "generic" };
  if (category === "files") return { label: path ? tf("act.row.readFile", { path: file }) : t("act.row.fileOp"), icon: "book", category: "files", detailKind: "generic" };
  if (/exec|terminal|shell|bash|run_command|command/.test(name)) {
    return { label: cmd ? tf("act.row.command", { cmd: short(cmd, 42) }) : t("act.row.commandGeneric"), icon: "terminal", category: "exec", detailKind: "generic" };
  }
  if (/skill/.test(name)) return { label: skillName ? tf("act.row.skill", { name: short(skillName, 30) }) : t("act.row.skillGeneric"), icon: "sparkles", category: "misc", detailKind: "generic" };
  if (name === "duckdb_query") return { label: t("act.row.queryData"), icon: "db", category: "docs", detailKind: "generic" };
  if (name === "describe_image") return { label: t("act.row.describeImage"), icon: "image", category: "files", detailKind: "generic" };
  if (name === "paper_outline" || name === "paper_build") return { label: t("act.row.paper"), icon: "doc", category: "docs", detailKind: "document" };
  if (name === "app_scaffold" || name === "app_check") return { label: t("act.row.appBuild"), icon: "code", category: "code", detailKind: "generic" };
  if (name === "delegate_task" || name === "spawn_job" || name === "job_status" || name === "task_board") {
    return { label: t("act.row.delegate"), icon: "layers", category: "misc", detailKind: "generic" };
  }
  if (name.startsWith("automation_")) return { label: t("act.row.automation"), icon: "clock", category: "misc", detailKind: "generic" };
  if (category === "memory") return { label: t("act.row.memorySearch"), icon: "db", category: "memory", detailKind: "generic" };
  return { label: tf("act.row.tool", { name: short(tool || "tool", 28) }), icon, category, detailKind: "generic" };
}

function resultMeta(tool: string, result?: string | null, cached?: boolean): string {
  if (cached) return t("act.meta.cached");
  if (!result) return "";
  const name = (tool || "").toLowerCase();
  const j = parseJson(result);
  if (j && typeof j === "object" && !Array.isArray(j)) {
    const obj = j as Record<string, unknown>;
    const err = typeof obj.error === "string" ? obj.error : "";
    const failed = obj.success === false || (!obj.results && !obj.sources && err);
    if (failed) return tf("act.meta.failed", { error: humanError(err || "unknown") });
    const results = Array.isArray(obj.results) ? obj.results : Array.isArray(obj.sources) ? obj.sources : null;
    if (results) {
      if (/search|research/.test(name)) return tf("act.meta.sources", { count: results.length });
      return tf("act.meta.results", { count: results.length });
    }
    for (const key of ["files", "items", "deliverables", "artifacts"]) {
      if (Array.isArray(obj[key])) return tf("act.meta.files", { count: (obj[key] as unknown[]).length });
    }
    if (typeof obj.pages === "number") return tf("act.meta.pages", { count: obj.pages });
    if (typeof obj.slides === "number") return tf("act.meta.pages", { count: obj.slides });
    // 不展示预览字数（事件流里的预览上限 500 字，显示字数既误导又与豆包不一致）：
    // 读取/抓取类统一给语义结果「已读取」，其它带 content 的工具视为已完成。
    if (typeof obj.content === "string") return /fetch|read|http|url|web|browser/.test(name) ? t("act.meta.read") : t("act.meta.done");
    if (typeof obj.text === "string" && /fetch|read/.test(name)) return t("act.meta.read");
    if (typeof obj.message === "string" && obj.message) return short(obj.message, 40);
    if (obj.success === true) return t("act.meta.done");
  }
  if (Array.isArray(j)) return tf("act.meta.results", { count: j.length });
  const text = result.trim();
  if (!text) return "";
  if (/^(error|失败)|http\s*[45]\d\d|traceback|exception/i.test(text)) {
    return tf("act.meta.failed", { error: humanError(text) });
  }
  if (/fetch|read/.test(name)) return t("act.meta.read");
  return "";
}

function detailKindFor(tool: string): ActivityRow["detailKind"] {
  const n = tool.toLowerCase();
  if (n.startsWith("code_session_")) return "code";
  if (isComputerTool(n)) return "computer";
  if (n.startsWith("browser_")) return "browser";
  if (n === "video_generate" || n === "model3d_generate") return "media";
  if (["make_pptx", "make_docx", "make_xlsx", "make_html", "run_python_analysis", "run_stata_analysis"].includes(n)) return "document";
  return "generic";
}

export function approvalActionLabel(tool: string, args?: Record<string, unknown> | null): string {
  return humanTool(tool || "tool", args).label;
}

export function approvalImpact(tool: string, args?: Record<string, unknown> | null): string {
  const name = (tool || "").toLowerCase();
  const url = pick(args, ["url", "href", "link"]);
  const path = pick(args, ["path", "file_path", "file", "filename", "target"]);
  const cmd = pick(args, ["command", "cmd", "script"]);
  if (/web_fetch|http|fetch|open_url|read_url|browser_open/.test(name)) {
    return tf("act.approval.impactWeb", { target: hostOf(url) || short(url, 40) || "外部网站" });
  }
  if (/write_file|edit_file|delete_file|apply_patch|file_write|remove_file/.test(name)) {
    return tf("act.approval.impactFile", { target: basename(path) || path || "本地文件" });
  }
  if (/exec|terminal|shell|bash|run_command/.test(name)) {
    return tf("act.approval.impactCmd", { target: short(cmd, 60) || "命令" });
  }
  return t("act.approval.impactGeneric");
}

// ---------------------------------------------------------------------------
// Grouping
// ---------------------------------------------------------------------------

function groupKeyForPhase(phase: TaskPhase | undefined, tools: string[]): { key: string; titleKey: StringKey; icon: string } {
  if (phase === "understanding") return { key: "understanding", titleKey: "act.group.understanding", icon: "brain" };
  if (phase === "planning") return { key: "planning", titleKey: "act.group.planning", icon: "plan" };
  if (phase === "verifying") return { key: "verifying", titleKey: "act.group.verify", icon: "shieldCheck" };
  if (phase === "delivering") return { key: "delivering", titleKey: "act.group.deliver", icon: "artifact" };
  if (phase === "authorization" || phase === "waiting") return { key: "authorization", titleKey: "act.group.authorization", icon: "shield" };
  if (phase === "failed") return { key: "failed", titleKey: "act.group.failed", icon: "alert" };
  if (phase === "delegating") return { key: "delegating", titleKey: "act.group.misc", icon: "layers" };
  // executing / unknown / missing: refine by tool mix
  const cats = new Set(tools.map((tool) => toolCategory(tool)));
  if (cats.size === 0 || (cats.size === 1 && cats.has("misc"))) return { key: "execute", titleKey: "act.group.execute", icon: "zap" };
  if (cats.size === 1) {
    const only = [...cats][0];
    const map: Record<ToolCategory, { key: string; titleKey: StringKey; icon: string }> = {
      search: { key: "search", titleKey: "act.group.search", icon: "search" },
      browse: { key: "browse", titleKey: "act.group.browse", icon: "globe" },
      files: { key: "files", titleKey: "act.group.files", icon: "folder" },
      docs: { key: "docs", titleKey: "act.group.docs", icon: "slide" },
      code: { key: "code", titleKey: "act.group.code", icon: "code" },
      exec: { key: "exec", titleKey: "act.group.exec", icon: "terminal" },
      memory: { key: "memory", titleKey: "act.group.memory", icon: "db" },
      computer: { key: "computer", titleKey: "act.group.computer", icon: "desktop" },
      misc: { key: "execute", titleKey: "act.group.execute", icon: "zap" },
    };
    return map[only];
  }
  if (cats.has("search") && cats.has("browse") && cats.size === 2) {
    return { key: "research", titleKey: "act.group.research", icon: "search" };
  }
  if (cats.has("code") || cats.has("exec")) return { key: "code", titleKey: "act.group.code", icon: "code" };
  return { key: "execute", titleKey: "act.group.execute", icon: "zap" };
}

type DraftRow = ActivityRow & { phase?: TaskPhase; tool?: string };

function buildRows(turn: Turn): DraftRow[] {
  const rows: DraftRow[] = [];
  let cur: DraftRow | null = null;
  const approvals = turn.authorizations?.length ? turn.authorizations : turn.authorization ? [turn.authorization] : [];

  for (const s of turn.steps || []) {
    if (s.kind === "thought") {
      rows.push({ id: `thought-${rows.length}`, kind: "thought", icon: "brain", label: t("act.row.thought"), status: "ok", result: s.text || "", phase: s.phase, at: s.at });
      cur = null;
    } else if (s.kind === "action") {
      const human = humanTool(s.tool || "tool", s.args);
      cur = {
        id: `tool-${rows.length}`,
        kind: "tool",
        tool: s.tool || "tool",
        icon: human.icon,
        label: human.label,
        status: "run",
        args: s.args,
        result: null,
        cached: !!s.cached,
        detailKind: detailKindFor(s.tool || ""),
        phase: s.phase,
        at: s.at,
      };
      rows.push(cur);
    } else if (s.kind === "observation") {
      if (cur && cur.kind === "tool" && cur.status === "run") {
        cur.result = s.text || "";
        cur.status = "ok";
        cur.cached = !!s.cached;
        const human = humanTool(cur.tool || "tool", cur.args);
        cur.meta = resultMeta(cur.tool || "tool", s.text, !!s.cached);
        cur.detailKind = human.detailKind || cur.detailKind;
      } else {
        const meta = resultMeta("", s.text, !!s.cached);
        rows.push({ id: `obs-${rows.length}`, kind: "observation", icon: "book", label: t("act.row.observation"), status: s.text ? "ok" : "ok", meta: meta || undefined, result: s.text || "", phase: s.phase, at: s.at });
        cur = null;
      }
    } else if (s.kind === "error") {
      if (cur && cur.kind === "tool" && cur.status === "run") {
        cur.status = "err";
        cur.result = s.text || "";
        cur.meta = tf("act.meta.failed", { error: humanError(s.text || "") });
      } else {
        rows.push({ id: `err-${rows.length}`, kind: "error", icon: "alert", label: t("act.row.error"), status: "err", meta: s.text ? short(s.text, 44) : undefined, result: s.text || "", phase: s.phase, at: s.at });
        cur = null;
      }
    } else if (s.kind === "approval") {
      const auth = approvals.find((a) => a.request_id && a.request_id === s.request_id) || (approvals.length === 1 ? approvals[0] : undefined);
      const human = humanTool(s.tool || "tool", s.args);
      const status = auth?.status || "pending";
      const statusMap: Record<string, ActivityStatus> = { pending: "pending", approved: "ok", denied: "err", expired: "err", needs_review: "pending" };
      rows.push({
        id: `approval-${s.request_id || rows.length}`,
        kind: "approval",
        tool: s.tool || "tool",
        icon: "shield",
        label: human.label,
        status: statusMap[status] || "pending",
        args: s.args,
        result: s.text || auth?.reason || "",
        requestId: s.request_id || auth?.request_id,
        phase: "authorization",
        at: s.at,
      });
      cur = null;
    }
  }
  if (cur && (cur as DraftRow).status === "run" && !turn.streaming) {
    (cur as DraftRow).status = "ok";
  }
  return rows;
}

function annotateRepeats(rows: ActivityRow[]): void {
  const seen = new Map<string, number>();
  for (const row of rows) {
    if (row.kind !== "tool") continue;
    const sig = `${row.tool}|${JSON.stringify(row.args || {})}`;
    const count = (seen.get(sig) || 0) + 1;
    seen.set(sig, count);
    if (count > 1) {
      row.meta = row.meta ? `${tf("act.meta.retry", { n: count })} · ${row.meta}` : tf("act.meta.retry", { n: count });
    }
  }
}

export function buildActivity(turn: Turn, _streaming = false): ActivityModel {
  const rows = buildRows(turn);
  const groups: ActivityGroup[] = [];

  let bucket: DraftRow[] = [];
  let bucketPhase: TaskPhase | undefined;
  let bucketKey = "";

  const flush = () => {
    if (bucket.length === 0) return;
    const tools = bucket.filter((r) => r.tool).map((r) => r.tool || "");
    const info = bucketPhase ? groupKeyForPhase(bucketPhase, tools) : groupKeyForPhase(undefined, tools);
    const allApprovals = bucketKey === "approval";
    const allThoughts = bucketKey === "thought";
    const title = allApprovals ? t("act.group.authorization") : allThoughts ? t("act.group.thought") : t(info.titleKey);
    const icon = allApprovals ? "shield" : allThoughts ? "brain" : info.icon;
    annotateRepeats(bucket);
    const done = bucket.filter((r) => r.status === "ok").length;
    const total = bucket.length;
    const status: ActivityStatus = bucket.some((r) => r.status === "run")
      ? "run"
      : bucket.some((r) => r.status === "pending")
        ? "pending"
        : bucket.some((r) => r.status === "err")
          ? "err"
          : "ok";
    groups.push({
      id: `${bucketKey || "group"}-${groups.length}`,
      title,
      icon,
      status,
      rows: bucket as ActivityRow[],
      done,
      total,
    });
    bucket = [];
    bucketPhase = undefined;
    bucketKey = "";
  };

  const bucketKeyOf = (row: DraftRow): string => {
    if (row.kind === "approval") return "approval";
    if (row.kind === "thought") return row.phase ? `phase:${row.phase}` : "thought";
    if (row.phase) return `phase:${row.phase}`;
    if (row.kind === "tool") return `cat:${toolCategory(row.tool || "")}`;
    return "cat:misc";
  };

  for (const row of rows) {
    const key = bucketKeyOf(row);
    if (bucket.length && key !== bucketKey) flush();
    if (bucket.length === 0) {
      bucketKey = key;
      bucketPhase = row.phase;
    }
    bucket.push(row);
  }
  flush();

  // A run that is still streaming and has no rows yet: no fake rows.
  let current: ActivityRow | undefined;
  for (const group of groups) {
    for (const row of group.rows) {
      if (row.status === "run" || row.status === "pending") current = row;
    }
  }
  return { groups, current };
}

/** Human label of the step currently executing (for the quiet live line). */
export function currentActivityLabel(turn?: Turn | null): string {
  if (!turn) return "";
  const { current } = buildActivity(turn, !!turn.streaming);
  if (!current) return "";
  if (current.kind === "approval") return t("act.approval.pending");
  return current.label;
}
