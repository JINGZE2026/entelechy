import { useState } from "react";
import { Icon } from "../lib/icons";

interface Props {
  name: string;
  args?: Record<string, unknown> | null;
  result?: string | null;
  status: "run" | "ok" | "err";
  cached?: boolean;
}

function toolIcon(name: string): string {
  const n = name.toLowerCase();
  if (n.includes("search") || n.includes("web")) return "search";
  if (n.includes("file") || n.includes("read") || n.includes("write")) return "book";
  if (n.includes("code") || n.includes("exec") || n.includes("run")) return "terminal";
  if (n.includes("db") || n.includes("sql") || n.includes("memory")) return "db";
  if (n.includes("http") || n.includes("fetch") || n.includes("request")) return "arrowDown";
  if (n.includes("plan") || n.includes("think") || n.includes("reason")) return "brain";
  if (n.includes("skill") || n.includes("evolve")) return "sparkles";
  return "tool";
}

// One-line summary of the tool's *primary* argument.
// Goal: reader can tell what the tool was asked to do without expanding.
// (Codex/WorkBuddy/DeepSeek all do this — they hide the full JSON by default.)
function summarizeArgs(name: string, args?: Record<string, unknown> | null): string {
  if (!args) return "";
  const primary = (args.query || args.url || args.path || args.input || args.command || args.task || args.text) as string | undefined;
  if (primary) return String(primary).slice(0, 80);
  for (const v of Object.values(args)) {
    if (typeof v === "string" && v.length > 0 && v.length < 80) return v;
  }
  return "";
}

// Compact result summary so the header can show "5 条结果" instead of a wall of JSON.
function summarizeResult(name: string, result?: string | null, cached?: boolean): string {
  if (!result) return "";
  if (cached) return "缓存命中";
  try {
    const j = JSON.parse(result);
    if (j && typeof j === "object") {
      if (Array.isArray(j.results)) return `${j.results.length} 条结果`;
      if (j.count != null) return `${j.count} 项`;
      if (j.success === false) return `失败：${j.error || ""}`.slice(0, 60);
      if (j.success === true) return "成功";
      if (typeof j.content === "string") return `${j.content.length} 字`;
    }
  } catch {
    // not JSON — fall through to length
  }
  // Strip leading whitespace/newlines for a tighter preview
  const trimmed = result.replace(/^\s+|\s+$/g, "");
  return trimmed.length > 40 ? `${trimmed.length} 字` : trimmed.slice(0, 40);
}

export default function ToolCallCard({ name, args, result, status, cached }: Props) {
  // Default to COLLAPSED — the full JSON body is now opt-in.
  // This matches Codex / WorkBuddy / DeepSeek: header is a single line, click to expand.
  const [open, setOpen] = useState(false);

  const statusLabel = status === "run" ? "执行中" : status === "ok" ? "完成" : "失败";
  const argSummary = summarizeArgs(name, args);
  const resultSummary = status === "ok" ? summarizeResult(name, result, cached) : status === "err" ? "失败" : "";

  return (
    <div className={`tool ${open ? "open" : ""}`}>
      <button type="button" className="tool__head" aria-expanded={open} onClick={() => setOpen((o) => !o)}>
        <span className="tool__ic"><Icon name={toolIcon(name)} size={14} /></span>
        <span className="tool__name">{name}</span>
        {argSummary && <span className="tool__arg" title={argSummary}>{argSummary}</span>}
        <span className={`tool__status ${status}`}>
          {status === "run" && <span className="spin" />}
          {statusLabel}
          {resultSummary && <span className="tool__summary"> · {resultSummary}</span>}
        </span>
        <span className="tool__caret"><Icon name="chevronRight" size={13} /></span>
      </button>
      {open && (args || result != null) && (
        <div className="tool__body">
          {args && Object.keys(args).length > 0 && (
            <div className="kv-block kv-block--compact">
              <div className="kv-block__t">参数</div>
              <pre>{JSON.stringify(args, null, 2)}</pre>
            </div>
          )}
          {result != null && (
            <div className="kv-block kv-block--compact">
              <div className="kv-block__t">
                结果 {cached && <span className="kv-block__cache">· 缓存命中</span>}
              </div>
              <pre>{result}</pre>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
