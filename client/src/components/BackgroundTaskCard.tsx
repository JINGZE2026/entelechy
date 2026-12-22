import { useEffect, useRef, useState } from "react";
import { Icon } from "../lib/icons";
import { Markdown } from "../lib/markdown";
import type { BackgroundTask, BackgroundTaskEvent } from "../types";

const STATE_LABEL: Record<BackgroundTask["state"], string> = {
  queued: "排队中",
  running: "运行中",
  paused: "已暂停",
  succeeded: "已完成",
  failed: "失败",
  cancelled: "已取消",
};

const STATE_TONE: Record<BackgroundTask["state"], string> = {
  queued: "bg-task__badge--queued",
  paused: "bg-task__badge--queued",
  running: "bg-task__badge--running",
  succeeded: "bg-task__badge--ok",
  failed: "bg-task__badge--err",
  cancelled: "bg-task__badge--err",
};

/** Render a running/completed background sub-agent task inline in the chat flow. */
export default function BackgroundTaskCard({
  task,
  events,
  onCancel,
  onPause,
  onResume,
  onRetry,
}: {
  task: BackgroundTask;
  events: BackgroundTaskEvent[];
  onCancel?: (taskId: string) => void;
  onPause?: (taskId: string) => void;
  onResume?: (taskId: string) => void;
  onRetry?: (taskId: string) => void;
}) {
  const [expanded, setExpanded] = useState(task.state === "running");
  const [showResult, setShowResult] = useState(false);
  const liveRef = useRef<HTMLDivElement>(null);
  const running = task.state === "queued" || task.state === "running";

  useEffect(() => {
    if (running && expanded && liveRef.current) {
      liveRef.current.scrollTop = liveRef.current.scrollHeight;
    }
  }, [events, running, expanded]);

  // Latest meaningful lines for the compact live view while running.
  const recent = events
    .filter((e) => e.type === "phase" || e.type === "thought" || e.type === "action" || e.type === "observation")
    .slice(-6);

  return (
    <div className={`bg-task ${running ? "bg-task--live" : ""}`}>
      <div className="bg-task__head">
        <button
          type="button"
          className="bg-task__toggle"
          aria-expanded={expanded}
          onClick={() => setExpanded((v) => !v)}
        >
          <span className="bg-task__ic">
            <Icon name={running ? "clock" : task.state === "paused" ? "pause" : task.state === "succeeded" ? "check" : "alert"} size={15} />
          </span>
          <span className="bg-task__title">
            <b>后台任务 · {task.title}</b>
            <span className="bg-task__meta">depth {task.depth} · {STATE_LABEL[task.state]} · 尝试 {(task.attempts ?? 0)}/{(task.max_retries ?? 0) + 1}</span>
          </span>
          <span className={`bg-task__badge ${STATE_TONE[task.state]}`}>{STATE_LABEL[task.state]}</span>
        </button>
        {running && onCancel && (
          <button type="button"
            className="bg-task__cancel"
            onClick={(e) => {
              e.stopPropagation();
              onCancel(task.id);
            }}
            title="取消任务"
          >
            取消
          </button>
        )}
        {running && onPause && (
          <button type="button"
            className="bg-task__cancel"
            onClick={(e) => {
              e.stopPropagation();
              onPause(task.id);
            }}
            title="暂停任务"
          >
            暂停
          </button>
        )}
        {task.state === "paused" && onResume && (
          <button type="button"
            className="bg-task__cancel"
            onClick={(e) => {
              e.stopPropagation();
              onResume(task.id);
            }}
            title="恢复任务"
          >
            恢复
          </button>
        )}
      </div>

      {expanded && (
        <div className="bg-task__live" ref={liveRef}>
          {running && task.progress != null && (
            <div className="bg-task__progress-wrap">
              <div className="bg-task__progress-bar"><span style={{ width: `${Math.max(0, Math.min(100, task.progress))}%` }} /></div>
              <span className="bg-task__progress-label">{Math.round(task.progress)}%{task.current_step ? ` · ${task.current_step}` : ""}</span>
            </div>
          )}
          {recent.length === 0 && running && (
            <div className="bg-task__line bg-task__line--dim">等待子代理启动…</div>
          )}
          {task.state === "paused" && (
            <div className="bg-task__line bg-task__line--dim">任务已暂停，可随时恢复</div>
          )}
          {recent.map((e, i) => (
            <div key={i} className={`bg-task__line bg-task__line--${e.type}`}>
              <span className="bg-task__kind">
                {e.type === "phase" ? `阶段 · ${e.phase || "—"}` : e.type === "thought" ? "思考" : e.type === "action" ? `动作 · ${e.tool}` : "观察"}
              </span>
              <span className="bg-task__text">
                {(e.content || (e.arguments ? JSON.stringify(e.arguments) : "")).slice(0, 200)}
              </span>
            </div>
          ))}
          {task.state === "failed" && task.error && (
            <div className="errline">{task.error}</div>
          )}
        </div>
      )}

      {!running && task.result && (
        <div className="bg-task__result">
          <button type="button" className="bg-task__toggle" onClick={() => setShowResult((v) => !v)}>
            {showResult ? "收起结果" : "查看结果"}
          </button>
          {showResult && (
            <div className="bg-task__result-body">
              <Markdown>{task.result}</Markdown>
            </div>
          )}
        </div>
      )}
      {!running && (task.state === "failed" || task.state === "cancelled") && onRetry && task.attempts <= task.max_retries && (
        <div className="bg-task__retry"><button type="button" className="bg-task__toggle" onClick={() => onRetry(task.id)}>重试任务</button></div>
      )}
    </div>
  );
}
