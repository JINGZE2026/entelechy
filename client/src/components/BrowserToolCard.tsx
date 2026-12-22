import { useState } from "react";
import { Icon } from "../lib/icons";
import { getApiBase } from "../api";

interface Props {
  name: string;
  args?: Record<string, unknown> | null;
  result?: string | null;
  status: "run" | "ok" | "err";
  onOpenInWorkbench?: (url: string) => void;
}

// Tool → friendly label
const STEP_META: Record<string, { label: string }> = {
  browser_navigate: { label: "打开页面" },
  browser_screenshot: { label: "页面截图" },
  browser_click: { label: "点击元素" },
  browser_fill: { label: "填写输入框" },
  browser_extract: { label: "提取页面内容" },
  browser_close: { label: "关闭浏览器" },
};

function parseResult(result?: string | null): Record<string, any> | null {
  if (!result) return null;
  try {
    const j = JSON.parse(result);
    return j && typeof j === "object" ? (j as Record<string, any>) : null;
  } catch {
    return null;
  }
}

export default function BrowserToolCard({ name, args, result, status, onOpenInWorkbench }: Props) {
  const [open, setOpen] = useState(true);
  const meta = STEP_META[name] || { label: name };
  const data = parseResult(result);
  const url = String(data?.url || args?.url || "");
  const shotUrl = data?.screenshot_url ? `${getApiBase()}${data.screenshot_url}` : "";
  const running = status === "run";
  const ok = data?.ok !== false;

  const links: string[] = Array.isArray(data?.links) ? data.links : [];
  const text = String(data?.text || "");
  const err = String(data?.error || data?.message || "");

  return (
    <div className={`tool browser-card${open ? " open" : ""}`}>
      <button type="button" className="tool__head" aria-expanded={open} onClick={() => setOpen((o) => !o)}>
        <span className="tool__ic"><Icon name="globe" size={14} /></span>
        <span className="tool__name">{meta.label}</span>
        {url && <span className="tool__arg" title={url}>{url}</span>}
        <span className={`tool__status ${running ? "run" : ok ? "ok" : "err"}`}>
          {running ? (
            <>
              <span className="spin" /> 执行中
            </>
          ) : ok ? (
            <>
              完成{shotUrl && <span className="tool__summary"> · 已截图</span>}
            </>
          ) : (
            <>失败</>
          )}
        </span>
        <span className="tool__caret"><Icon name="chevronRight" size={13} /></span>
      </button>

      {(open || running) && (
        <div className="tool__body">
          {url && onOpenInWorkbench && (
            <div className="browser-card-actions">
              <button type="button" className="chip" onClick={() => onOpenInWorkbench(url)}>
                <Icon name="externalLink" size={12} /> 在工作台打开
              </button>
            </div>
          )}
          {/* Page chrome + screenshot (Codex-style) */}
          {shotUrl && (
            <div className="browser-card-shot">
              <div className="browser-card-chrome">
                <span className="traffic r" /><span className="traffic y" /><span className="traffic g" />
                <span className="browser-card-url" title={url}>{url || "…"}</span>
              </div>
              <img src={shotUrl} alt="page screenshot" loading="lazy" />
            </div>
          )}

          {err && <div className="browser-card-err">⚠ {err}</div>}

          {links.length > 0 && (
            <div className="kv-block kv-block--compact">
              <div className="kv-block__t">链接（{links.length}）</div>
              <div className="browser-card-links">
                {links.map((l, i) => (
                  <a key={i} href={l} target="_blank" rel="noreferrer" title={l}>{l}</a>
                ))}
              </div>
            </div>
          )}

          {text && (
            <div className="kv-block kv-block--compact">
              <div className="kv-block__t">页面内容</div>
              <pre>{text}</pre>
            </div>
          )}

          {result && !shotUrl && !err && !text && !links.length && (
            <div className="kv-block kv-block--compact">
              <div className="kv-block__t">结果</div>
              <pre>{result}</pre>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
