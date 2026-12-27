import { useState } from "react";
import { Icon } from "../lib/icons";
import { getApiBase } from "../api";
import { approvalActionLabel } from "../lib/activity";
import { t, tf } from "../i18n/strings";

interface Props {
  name: string;
  args?: Record<string, unknown> | null;
  result?: string | null;
  status: "run" | "ok" | "err";
}

function parseResult(result?: string | null): Record<string, any> | null {
  if (!result) return null;
  try {
    const parsed = JSON.parse(result);
    return parsed && typeof parsed === "object" && !Array.isArray(parsed) ? (parsed as Record<string, any>) : null;
  } catch {
    return null;
  }
}

function boundsText(bounds: any): string {
  if (!bounds || typeof bounds !== "object") return "";
  const { x, y, width, height } = bounds;
  if (typeof x !== "number" || typeof y !== "number") return "";
  return `${Math.round(x)},${Math.round(y)} · ${Math.round(width || 0)}×${Math.round(height || 0)}`;
}

/** computer use（macOS GUI 直操）工具卡：内联截图 + 窗口列表 / 界面元素树。 */
export default function ComputerToolCard({ name, args, result, status }: Props) {
  const [open, setOpen] = useState(true);
  const data = parseResult(result);
  const label = approvalActionLabel(name, args);
  const shotUrl = data?.screenshot_url ? `${getApiBase()}${data.screenshot_url}` : "";
  const running = status === "run";
  const ok = data?.success !== false;
  const err = String(data?.error || "");
  const elements: any[] = Array.isArray(data?.elements) ? data.elements.slice(0, 14) : [];
  const windows: any[] = Array.isArray(data?.windows) ? data.windows.slice(0, 10) : [];
  const meta: string[] = [];
  if (typeof data?.width === "number" && typeof data?.height === "number") {
    meta.push(`${data.width}×${data.height}`);
  }
  if (typeof data?.total_elements === "number") {
    meta.push(tf("act.computer.elements", { count: data.total_elements }));
  }
  if (typeof data?.total === "number") {
    meta.push(tf("act.computer.windows", { count: data.total }));
  }
  if (data?.frontmost_app?.name) meta.push(String(data.frontmost_app.name));
  const showRaw = !shotUrl && elements.length === 0 && windows.length === 0 && !err && !!result;

  return (
    <div className={`tool computer-card${open ? " open" : ""}`}>
      <button type="button" className="tool__head" aria-expanded={open} onClick={() => setOpen((o) => !o)}>
        <span className="tool__ic"><Icon name="desktop" size={14} /></span>
        <span className="tool__name">{label}</span>
        {meta.length > 0 && <span className="tool__arg">{meta.join(" · ")}</span>}
        <span className={`tool__status ${running ? "run" : ok ? "ok" : "err"}`}>
          {running ? (
            <>
              <span className="spin" /> 执行中
            </>
          ) : ok ? (
            <>完成{shotUrl && <span className="tool__summary"> · 已截图</span>}</>
          ) : (
            <>失败</>
          )}
        </span>
        <span className="tool__caret"><Icon name="chevronRight" size={13} /></span>
      </button>

      {(open || running) && (
        <div className="tool__body">
          {err && <div className="browser-card-err">⚠ {err}</div>}

          {shotUrl && (
            <div className="computer-card-shot">
              <div className="browser-card-chrome">
                <span className="traffic r" /><span className="traffic y" /><span className="traffic g" />
                <span className="browser-card-url">
                  {t("act.computer.screenshot")}
                  {data?.frontmost_app?.name ? ` · ${data.frontmost_app.name}` : ""}
                </span>
              </div>
              <img src={shotUrl} alt="computer screenshot" loading="lazy" />
            </div>
          )}

          {windows.length > 0 && (
            <div className="computer-card-list">
              {windows.map((win, i) => (
                <div className="computer-card-row" key={win.window_number ?? i}>
                  <span className="computer-card-role">{String(win.app || "—")}</span>
                  <span className="computer-card-title">{String(win.title || "")}</span>
                  <span className="computer-card-bounds">{boundsText(win.bounds)}</span>
                </div>
              ))}
            </div>
          )}

          {elements.length > 0 && (
            <div className="computer-card-list">
              {elements.map((el, i) => (
                <div className="computer-card-row" key={el.index ?? i}>
                  <span className="computer-card-idx">#{el.index ?? i}</span>
                  <span className="computer-card-role">{String(el.role || "")}</span>
                  <span className="computer-card-title">
                    {String(el.title || el.value || el.description || "")}
                  </span>
                  <span className="computer-card-bounds">{boundsText(el.bounds)}</span>
                </div>
              ))}
            </div>
          )}

          {showRaw && <pre className="computer-card-raw">{result}</pre>}
        </div>
      )}
    </div>
  );
}
