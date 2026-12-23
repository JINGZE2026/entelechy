import { memo, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { t, tf } from "../i18n/strings";
import { modelCapabilityKeys } from "../lib/models";
import { windowTurns } from "../lib/turnWindow";
import type { BackgroundTask, BackgroundTaskEvent, SessionItem, Step, Turn } from "../types";
import { Icon } from "../lib/icons";
import { Markdown } from "../lib/markdown";
import ToolCallCard from "./ToolCallCard";
import CodeToolCard from "./CodeToolCard";
import BrowserToolCard from "./BrowserToolCard";
import MediaToolCard from "./MediaToolCard";
import DocumentToolCard from "./DocumentToolCard";
import BackgroundTaskCard from "./BackgroundTaskCard";
import ResearchCard from "./ResearchCard";
import PlanCard from "./PlanCard";
import QualityCard from "./QualityCard";
import { fmtTime } from "../lib/util";
import { formatTaskDuration, hasTaskActivity, liveActivityCopy, turnDuration, turnStartMs } from "../lib/taskSummary";
import { transcribeVoice, uploadFile, getFsTree, type CheckpointMeta, type FsNode, type ModelProviderInfo, type SandboxStatus, type WorkspaceTrustStatus } from "../api";
import { useToast } from "./Toast";

export interface BgTaskEntry {
  task: BackgroundTask;
  events: BackgroundTaskEvent[];
}

interface Props {
  turns: Turn[];
  busy: boolean;
  mode: "task" | "chat";
  onModeChange: (m: "task" | "chat") => void;
  onSend: (text: string, fileIds?: string[]) => void;
  onStop: () => void;
  canPauseRun?: boolean;
  runPaused?: boolean;
  onPauseRun?: () => void;
  onResumeRun?: () => void;
  inspectorOpen: boolean;
  onToggleInspector: () => void;
  inspectorToggleLabel?: string;
  model: { provider: string; model: string } | null;
  models: ModelProviderInfo[];
  onSelectModel: (provider: string, model: string) => void;
  /** Setup state: no usable model API key yet. */
  needsSetup?: boolean;
  setupDismissed?: boolean;
  onDismissSetup?: () => void;
  onOpenSettings?: () => void;
  onRetryLast?: () => void;
  apiBase?: string;
  sandbox?: SandboxStatus | null;
  workspaceTrust?: WorkspaceTrustStatus | null;
  onOpenProject?: () => void;
  onOpenSkills?: () => void;
  project?: string;
  folder?: string;
  /** Title of the loaded session (falls back to 新工作任务). */
  sessionTitle?: string;
  /** Available projects for the project dropdown. */
  projects?: string[];
  onSelectProject?: (p: string) => void;
  /** Open native folder picker to attach a local directory. */
  onChooseFolder?: () => void;
  /** Permission mode for the dropdown selector. */
  permissionMode?: "suggest" | "auto_edit" | "full_auto" | "plan";
  onPermissionModeChange?: (mode: "suggest" | "auto_edit" | "full_auto" | "plan") => void;
  /** Installed skills for the skill dropdown. */
  skills?: { name: string; version: string; use_count: number; success_rate: number }[];
  onUseSkill?: (name: string) => void;
  checkpoints?: CheckpointMeta[];
  onRestoreCheckpoint?: (checkpoint: CheckpointMeta) => void;
  /** Background tasks keyed by task id, for inline cards. */
  bgTasks?: Record<string, BgTaskEntry>;
  onCancelBgTask?: (taskId: string) => void;
  onPauseBgTask?: (taskId: string) => void;
  onResumeBgTask?: (taskId: string) => void;
  onRetryBgTask?: (taskId: string) => void;
  onApprovePermission?: (authorization: NonNullable<Turn["authorization"]>, decision: "allowed_once" | "denied") => void;
  onOpenBrowser?: (url: string) => void;
  onOpenArtifacts?: () => void;
  draftRequest?: { text: string; nonce: number } | null;
  /** 欢迎区「最近继续」：最近会话（最多展示 2 条）。 */
  recentSessions?: SessionItem[];
  onOpenSession?: (id: string) => void;
}

type Attachment = {
  id: string;
  name: string;
  size: number;
  type: string;
  fileId?: string;
  content?: string;
  truncated?: boolean;
};

const TEXT_FILE_RE = /\.(txt|md|mdx|json|csv|tsv|js|jsx|ts|tsx|py|rs|go|java|c|cpp|h|css|scss|html|xml|yaml|yml|toml|log|sql)$/i;

const SCENES = ["全部", "调研分析", "写文档", "代码开发", "数据处理"] as const;

const PROMPTS = [
  {
    i: "folder",
    cat: "调研分析",
    b: "梳理当前项目",
    s: "扫描结构、依赖与风险，按优先级列出注意点",
    e: "例如：找出重复代码与失效配置",
    prompt: "请扫描当前项目，梳理整体结构、关键依赖与潜在风险，按优先级列出需要关注的点。",
  },
  {
    i: "tool",
    cat: "代码开发",
    b: "修复这个 Bug",
    s: "粘贴报错或现象，定位根因并修复验证",
    e: "例如：crash 日志、接口 500",
    prompt: "我遇到了一个 bug，请先定位问题根因，给出修复方案并实现，最后运行测试验证修复有效。",
  },
  {
    i: "listChecks",
    cat: "写文档",
    b: "整理会议记录",
    s: "提取关键决定与待办，输出行动清单",
    e: "例如：本周产品周会纪要",
    prompt: "请整理我的会议记录，提取关键决定、待办事项与负责人，输出一份清晰的行动清单。",
  },
  {
    i: "chart",
    cat: "数据处理",
    b: "分析这份数据",
    s: "关键指标、趋势与异常，给出可执行结论",
    e: "例如：销售 CSV、打卡表格",
    prompt: "请分析我提供的这份数据（文件或表格），说明关键指标、趋势与异常点，给出可执行的结论。",
  },
];

type PresetId = "standard" | "research" | "code" | "minimal";

const PRESETS: { id: PresetId; label: string; desc: string }[] = [
  { id: "standard", label: "标准", desc: "任务模式 · 每次确认关键操作" },
  { id: "research", label: "研究", desc: "任务模式 · 自动读取，写入前确认" },
  { id: "code", label: "代码", desc: "任务模式 · 自动编辑与验证" },
  { id: "minimal", label: "极简", desc: "聊天模式 · 不调用工具" },
];

type SlashCmd = {
  id: string;
  label: string;
  desc: string;
};

const SLASH_COMMANDS: SlashCmd[] = [
  { id: "plan", label: "/计划", desc: "先把执行计划写清楚再动手" },
  { id: "research", label: "/调研", desc: "发起带来源的深度调研" },
  { id: "summarize", label: "/总结", desc: "总结当前进度与下一步建议" },
  { id: "task", label: "/任务", desc: "切换到任务模式（可调用工具）" },
  { id: "chat", label: "/聊天", desc: "切换到纯聊天模式" },
  { id: "skill", label: "/技能", desc: "打开技能与连接器选择" },
];

type ClarifyState = {
  question: string;
  options: string[];
  original: string;
};

function clarifyOptionsFor(goal: string): ClarifyState {
  const g = goal.toLowerCase();
  let options: string[];
  if (/bug|报错|修复|重构|代码|开发|测试|接口/.test(g)) {
    options = ["先给出实现方案，确认后再改代码", "直接修改并运行相关测试验证", "只做只读定位，不修改文件"];
  } else if (/调研|分析|报告|数据|对比|研究/.test(g)) {
    options = ["先列出研究提纲与来源范围", "直接检索并输出带来源的结论", "只聚焦 3 个最关键的问题"];
  } else {
    options = ["直接开始执行，遇到风险再问我", "先给出计划，确认后再执行", "先列 2–3 个关键问题让我确认"];
  }
  return { question: "开始前确认：希望我按哪种方式推进？", options, original: goal };
}

function flattenFiles(nodes: FsNode[], root: string, out: { name: string; path: string }[], limit = 24): void {
  for (const node of nodes) {
    if (out.length >= limit) return;
    const rel = root && node.path.startsWith(root) ? node.path.slice(root.length).replace(/^\/+/, "") : node.path;
    if (node.type === "file") out.push({ name: node.name, path: rel || node.name });
    if (node.children?.length) flattenFiles(node.children, root, out, limit);
  }
}

// --- audio helpers for voice input (P2-3) ---
async function mediaBlobToWav(blob: Blob): Promise<Blob> {
  const buf = await blob.arrayBuffer();
  const Ctx: any =
    (window as any).AudioContext || (window as any).webkitAudioContext;
  const ctx = new Ctx();
  try {
    const decoded: AudioBuffer = await ctx.decodeAudioData(buf.slice(0));
    const targetRate = 16000;
    const Offline: any = (window as any).OfflineAudioContext || (window as any).webkitOfflineAudioContext;
    const offline = new Offline(1, Math.ceil(decoded.duration * targetRate), targetRate);
    // Mix down to mono
    const mono = offline.createBuffer(1, decoded.length, decoded.sampleRate);
    const out = mono.getChannelData(0);
    for (let i = 0; i < decoded.length; i++) {
      let s = 0;
      for (let c = 0; c < decoded.numberOfChannels; c++) s += decoded.getChannelData(c)[i];
      out[i] = s / decoded.numberOfChannels;
    }
    const src = offline.createBufferSource();
    src.buffer = mono;
    src.connect(offline.destination);
    src.start(0);
    const rendered: AudioBuffer = await offline.startRendering();
    return audioBufferToWav(rendered);
  } finally {
    try {
      await ctx.close();
    } catch {
      // Some older WebKit builds do not implement AudioContext.close().
    }
  }
}

function audioBufferToWav(buffer: AudioBuffer): Blob {
  const numCh = buffer.numberOfChannels;
  const sampleRate = buffer.sampleRate;
  const samples = buffer.getChannelData(0);
  const dataSize = samples.length * 2;
  const ab = new ArrayBuffer(44 + dataSize);
  const view = new DataView(ab);
  let off = 0;
  const wStr = (s: string) => { for (let i = 0; i < s.length; i++) view.setUint8(off++, s.charCodeAt(i)); };
  const wU32 = (v: number) => { view.setUint32(off, v, true); off += 4; };
  const wU16 = (v: number) => { view.setUint16(off, v, true); off += 2; };
  wStr("RIFF"); wU32(36 + dataSize); wStr("WAVE");
  wStr("fmt "); wU32(16); wU16(1); wU16(numCh); wU32(sampleRate);
  wU32(sampleRate * numCh * 2); wU16(numCh * 2); wU16(16);
  wStr("data"); wU32(dataSize);
  for (let i = 0; i < samples.length; i++) {
    const s = Math.max(-1, Math.min(1, samples[i]));
    view.setInt16(off, s < 0 ? s * 0x8000 : s * 0x7fff, true);
    off += 2;
  }
  return new Blob([ab], { type: "audio/wav" });
}

// --- group steps into renderable blocks ---
type Block =
  | { type: "thought"; texts: string[] }
  | { type: "tool"; name: string; args?: Record<string, unknown> | null; result: string | null; status: "run" | "ok" | "err"; cached: boolean }
  | { type: "obs"; text: string }
  | { type: "error"; text: string };

function buildBlocks(steps: Step[], streaming: boolean): Block[] {
  const blocks: Block[] = [];
  let cur: Extract<Block, { type: "tool" }> | null = null;
  for (const s of steps) {
    if (s.kind === "thought") {
      const last = blocks[blocks.length - 1];
      if (last && last.type === "thought") last.texts.push(s.text || "");
      else blocks.push({ type: "thought", texts: [s.text || ""] });
    } else if (s.kind === "action") {
      cur = { type: "tool", name: s.tool || "tool", args: s.args, result: null, status: "run", cached: false };
      blocks.push(cur);
    } else if (s.kind === "observation") {
      if (cur && cur.status === "run") {
        cur.result = s.text || "";
        cur.status = "ok";
        cur.cached = !!s.cached;
      } else blocks.push({ type: "obs", text: s.text || "" });
    } else if (s.kind === "error") {
      if (cur && cur.status === "run") {
        cur.status = "err";
        cur.result = s.text || "";
      } else blocks.push({ type: "error", text: s.text || "" });
    }
  }
  if (streaming && cur && cur.status === "run") {
    // keep spinner
  } else if (cur && cur.status === "run") {
    cur.status = "ok";
  }
  return blocks;
}

function ThoughtBlock({ texts, streaming }: { texts: string[]; streaming: boolean }) {
  const [open, setOpen] = useState(streaming);
  useEffect(() => setOpen(streaming), [streaming]);
  const total = texts.join("\n").length;
  return (
    <div className="thought">
      <button type="button" className="thought__h" aria-expanded={open} onClick={() => setOpen((o) => !o)}>
        <Icon name="brain" size={13} />
        推理过程
        <span style={{ color: "var(--text-3)", fontWeight: 400, marginLeft: 4 }}>
          {total > 0 ? `${total} 字` : streaming ? "思考中…" : ""}
        </span>
        <span style={{ marginLeft: "auto", color: "var(--text-3)" }}>
          <Icon name={open ? "chevronDown" : "chevronRight"} size={13} />
        </span>
      </button>
      {open && texts.map((t, i) => <div key={i} style={{ whiteSpace: "pre-wrap", wordBreak: "break-word" }}>{t}</div>)}
    </div>
  );
}

function AuthorizationCard({
  authorization,
  onApprove,
}: {
  authorization: NonNullable<Turn["authorization"]>;
  onApprove?: (authorization: NonNullable<Turn["authorization"]>, decision: "allowed_once" | "denied") => void;
}) {
  const pending = authorization.status === "pending";
  const labels: Record<NonNullable<Turn["authorization"]>["status"], string> = {
    pending: "待审批",
    approved: "已批准",
    denied: "已拒绝",
    expired: "已过期",
    needs_review: "需核查",
  };
  return (
    <div className={`authorization-card authorization-card--${authorization.status}`} role="status">
      <div className="authorization-card__head">
        <span className="authorization-card__ic" aria-hidden="true">
          <Icon name={authorization.status === "approved" ? "shieldCheck" : authorization.status === "denied" ? "shieldAlert" : authorization.status === "expired" ? "clock" : "shield"} size={15} />
        </span>
        <strong>{labels[authorization.status] || "待审批"}</strong>
        <code>{authorization.tool}</code>
      </div>
      <div className="authorization-card__reason">{authorization.reason || "该工具将执行可能影响项目或外部环境的操作。"}</div>
      {authorization.arguments && <pre className="authorization-card__args">{JSON.stringify(authorization.arguments, null, 2)}</pre>}
      {pending && onApprove && <div className="authorization-card__actions">
        <button type="button" className="chip chip--primary" onClick={() => onApprove(authorization, "allowed_once")}>允许一次</button>
        <button type="button" className="chip" onClick={() => onApprove(authorization, "denied")}>拒绝</button>
      </div>}
    </div>
  );
}

function useTurnElapsed(turn: Turn): string {
  const active = Boolean(turn.streaming);
  const [now, setNow] = useState(() => Date.now());
  const fallbackStart = useRef<number | null>(null);
  if (active && fallbackStart.current === null) fallbackStart.current = Date.now();
  useEffect(() => {
    if (!active) return;
    setNow(Date.now());
    const id = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(id);
  }, [active]);
  if (!active) return turnDuration(turn);
  const start = turnStartMs(turn) ?? fallbackStart.current ?? now;
  return formatTaskDuration(Math.max(1000, now - start));
}

function AssistantView({
  turn,
  bgTasks,
  onCancelBgTask,
  onPauseBgTask,
  onResumeBgTask,
  onRetryBgTask,
  onApprovePermission,
  onOpenBrowser,
  onOpenArtifacts,
  onRetry,
  onOpenSettings,
  apiBase,
}: {
  turn: Turn;
  bgTasks: Record<string, BgTaskEntry>;
  onCancelBgTask?: (taskId: string) => void;
  onPauseBgTask?: (taskId: string) => void;
  onResumeBgTask?: (taskId: string) => void;
  onRetryBgTask?: (taskId: string) => void;
  onApprovePermission?: (authorization: NonNullable<Turn["authorization"]>, decision: "allowed_once" | "denied") => void;
  onOpenBrowser?: (url: string) => void;
  onOpenArtifacts?: () => void;
  onRetry?: () => void;
  onOpenSettings?: () => void;
  apiBase?: string;
}) {
  const blocks = buildBlocks(turn.steps, !!turn.streaming);
  const elapsed = useTurnElapsed(turn);
  const live = liveActivityCopy(turn);
  // WorkBuddy pattern: elapsed + live status live inside the assistant message,
  // never as a separate task shell above the thread. Plain Q&A shows neither.
  const showElapsed = hasTaskActivity(turn) || (Boolean(turn.streaming) && (Boolean(turn.phase) || turn.steps.length > 0));
  return (
    <>
      {showElapsed && elapsed && <div className="msg__elapsed">{tf("chat.elapsed", { elapsed })}</div>}
      {turn.plan && <PlanCard plan={turn.plan} streaming={!!turn.streaming} />}
      {turn.quality && (
        <QualityCard
          quality={turn.quality}
          report={turn.executionReport}
          streaming={!!turn.streaming}
        />
      )}
      {blocks.length > 0 && <div className="turn-steps">
      {blocks.map((b, i) => {
        if (b.type === "thought") return <ThoughtBlock key={i} texts={b.texts} streaming={!!turn.streaming} />;
        if (b.type === "tool") {
          // Code-agent tools get a dedicated card (branch / tests / PR states).
          if (b.name.startsWith("code_session_"))
            return (
              <CodeToolCard key={i} name={b.name} args={b.args} result={b.result} status={b.status} />
            );
          // Browser tools get a Codex-style card (chrome + screenshot inline).
          if (b.name.startsWith("browser_"))
            return (
              <BrowserToolCard key={i} name={b.name} args={b.args} result={b.result} status={b.status} onOpenInWorkbench={onOpenBrowser} />
            );
          // Media generation tools render the actual video / 3D download card.
          if (b.name === "video_generate" || b.name === "model3d_generate")
            return (
              <MediaToolCard key={i} name={b.name} args={b.args} result={b.result} status={b.status} />
            );
          // Document generation tools render a file delivery card.
          if (["make_pptx", "make_docx", "make_xlsx", "make_html", "run_python_analysis", "run_stata_analysis"].includes(b.name))
            return (
              <DocumentToolCard key={i} name={b.name} args={b.args} result={b.result} status={b.status} />
            );
          return (
            <ToolCallCard key={i} name={b.name} args={b.args} result={b.result} status={b.status} cached={b.cached} />
          );
        }
        if (b.type === "obs")
          return (
            <div key={i} className="kv-block kv-block--compact">
              <div className="kv-block__t">观察</div>
              <pre>{b.text}</pre>
            </div>
          );
        return (
          <div key={i} className="errline">
            <Icon name="alert" size={15} />
            {b.text}
          </div>
        );
      })}
      </div>}
      {turn.research && <ResearchCard research={turn.research} />}
      {(turn.authorizations?.length ? turn.authorizations : turn.authorization ? [turn.authorization] : []).map(
        (authorization, index) => (
          <AuthorizationCard
            key={authorization.request_id || `authorization-${index}`}
            authorization={authorization}
            onApprove={onApprovePermission}
          />
        )
      )}
      {turn.bgTaskId && bgTasks[turn.bgTaskId] && (
        <BackgroundTaskCard
          task={bgTasks[turn.bgTaskId].task}
          events={bgTasks[turn.bgTaskId].events}
          onCancel={onCancelBgTask}
          onPause={onPauseBgTask}
          onResume={onResumeBgTask}
          onRetry={onRetryBgTask}
        />
      )}
      {turn.content ? (
        <Markdown>{turn.content}</Markdown>
      ) : (
        turn.streaming && !turn.research && !turn.plan && !live && (
          <div className="answer" style={{ color: "var(--text-3)" }}>
            {t("chat.thinking")}<span className="caret" />
          </div>
        )
      )}
      {turn.streaming && turn.content && <span className="caret" />}
      {live && (
        <div className="msg__live" role="status" aria-live="polite">
          <span className="msg__live-spinner" aria-hidden="true" />
          {live}
        </div>
      )}
      {turn.failure && (() => {
        const f = turn.failure;
        const auth = f.kind === "auth";
        const net = f.kind === "network" || f.kind === "timeout";
        const title = auth ? t("chat.error.auth.title") : net ? t("chat.error.network.title") : t("chat.error.generic.title");
        const desc = auth
          ? tf("chat.error.auth.desc", { status: f.status ?? 401 })
          : net
            ? tf("chat.error.network.desc", { base: f.base || apiBase || "—" })
            : f.message;
        return (
          <div className={`chat-error chat-error--${f.kind}`} role="alert">
            <div className="chat-error__head">
              <Icon name={auth ? "lock" : "alert"} size={15} />
              <strong>{title}</strong>
            </div>
            <p className="chat-error__desc">{desc}</p>
            {net && f.base && <p className="chat-error__meta">{tf("chat.error.baseHint", { base: f.base })}</p>}
            <div className="chat-error__actions">
              {auth && onOpenSettings && (
                <button type="button" className="chip chip--primary" onClick={onOpenSettings}>
                  {t("chat.error.openSettings")}
                </button>
              )}
              {onRetry && (
                <button type="button" className={`chip${!auth ? " chip--primary" : ""}`} onClick={onRetry}>
                  {t("chat.error.retry")}
                </button>
              )}
              {net && onOpenSettings && (
                <button type="button" className="chip" onClick={onOpenSettings}>
                  {t("chat.error.openSettings")}
                </button>
              )}
            </div>
          </div>
        );
      })()}
      {!turn.streaming && turn.deliverables && turn.deliverables.length > 0 && (
        <div className="turn-deliverables" aria-label="产物">
          {turn.deliverables.slice(0, 6).map((item) => (
            <button
              type="button"
              key={item}
              className="turn-deliverable"
              onClick={() => onOpenArtifacts?.()}
              title="在成果工作台打开"
            >
              <span className="turn-deliverable__ic"><Icon name={deliverableIcon(item)} size={16} /></span>
              <span className="turn-deliverable__name">{item}</span>
              <span className="turn-deliverable__open">打开 <Icon name="chevronRight" size={12} /></span>
            </button>
          ))}
        </div>
      )}
    </>
  );
}

function deliverableIcon(name: string): string {
  if (/\.(pptx?|key)$/i.test(name)) return "slide";
  if (/\.(xlsx?|csv|tsv)$/i.test(name)) return "sheet";
  if (/\.(png|jpe?g|webp|gif|svg)$/i.test(name)) return "image";
  if (/\.(md|markdown|html?)$/i.test(name)) return "doc";
  return "artifact";
}

const Message = memo(function Message({
  turn,
  bgTasks,
  onCancelBgTask,
  onPauseBgTask,
  onResumeBgTask,
  onRetryBgTask,
  onApprovePermission,
  onOpenBrowser,
  onOpenArtifacts,
  onRetry,
  onOpenSettings,
  apiBase,
}: {
  turn: Turn;
  bgTasks: Record<string, BgTaskEntry>;
  onCancelBgTask?: (taskId: string) => void;
  onPauseBgTask?: (taskId: string) => void;
  onResumeBgTask?: (taskId: string) => void;
  onRetryBgTask?: (taskId: string) => void;
  onApprovePermission?: (authorization: NonNullable<Turn["authorization"]>, decision: "allowed_once" | "denied") => void;
  onOpenBrowser?: (url: string) => void;
  onOpenArtifacts?: () => void;
  onRetry?: () => void;
  onOpenSettings?: () => void;
  apiBase?: string;
}) {
  const isUser = turn.role === "user";
  // User side renders as a pure pill (no avatar / role chrome) — the modern
  // reading-flow pattern used by Codex/ChatGPT; the assistant keeps its mark.
  if (isUser) {
    return (
      <div className="msg msg--user">
        <div className="msg__body">
          <div className="bubble">{turn.content}</div>
          <span className="msg__time">{fmtTime((turn as any).ts)}</span>
        </div>
      </div>
    );
  }
  return (
    <div className="msg msg--assistant">
      <div className="msg__ava">
        <img src="/logo-mark-transparent.png" alt="" className="msg__logo" aria-hidden />
      </div>
      <div className="msg__body">
        <div className="msg__role">
          Entelechy
          <span className="msg__time">{fmtTime((turn as any).ts)}</span>
        </div>
        <AssistantView turn={turn} bgTasks={bgTasks} onCancelBgTask={onCancelBgTask} onPauseBgTask={onPauseBgTask} onResumeBgTask={onResumeBgTask} onRetryBgTask={onRetryBgTask} onApprovePermission={onApprovePermission} onOpenBrowser={onOpenBrowser} onOpenArtifacts={onOpenArtifacts} onRetry={onRetry} onOpenSettings={onOpenSettings} apiBase={apiBase} />
      </div>
    </div>
  );
});

export default function ChatPanel({ turns, busy, mode, onModeChange, onSend, onStop, canPauseRun, runPaused, onPauseRun, onResumeRun, inspectorOpen, onToggleInspector, inspectorToggleLabel, model, models, onSelectModel, needsSetup, setupDismissed, onDismissSetup, onOpenSettings, onRetryLast, apiBase, sandbox, workspaceTrust, project, folder, sessionTitle, projects = [], onSelectProject, onChooseFolder, permissionMode, onPermissionModeChange, skills = [], onUseSkill, onOpenSkills, checkpoints: _checkpoints = [], onRestoreCheckpoint: _onRestoreCheckpoint, bgTasks = {}, onCancelBgTask, onPauseBgTask, onResumeBgTask, onRetryBgTask, onApprovePermission, onOpenBrowser, onOpenArtifacts, draftRequest, recentSessions = [], onOpenSession }: Props) {
  const greeting = (() => {
    const h = new Date().getHours();
    if (h < 12) return t("chat.greeting.morning");
    if (h < 18) return t("chat.greeting.afternoon");
    return t("chat.greeting.evening");
  })();
  const sessionTitleText = (sessionTitle || "").trim() || t("sidebar.newTask");
  const currentProviderInfo = model ? models.find((g) => g.provider === model.provider) : null;
  const modelUnavailable = Boolean(needsSetup) || currentProviderInfo?.has_key === false;
  const [scene, setScene] = useState<string>("全部");
  const [visibleLimit, setVisibleLimit] = useState(60);
  const { visible: visibleTurns, hidden: hiddenTurns } = useMemo(
    () => windowTurns(turns, visibleLimit),
    [turns, visibleLimit],
  );
  const [previewPrompt, setPreviewPrompt] = useState<string | null>(null);
  const [text, setText] = useState("");
  const [attachments, setAttachments] = useState<Attachment[]>([]);
  const [dragActive, setDragActive] = useState(false);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const scrollRef = useRef<HTMLDivElement>(null);
  const taRef = useRef<HTMLTextAreaElement>(null);
  const scrollRafRef = useRef<number | null>(null);
  const stickRef = useRef(true);
  const [showJump, setShowJump] = useState(false);
  const toast = useToast();
  const [recording, setRecording] = useState(false);
  const [analysing, setAnalysing] = useState(false);
  const [modelMenuOpen, setModelMenuOpen] = useState(false);
  const [projMenuOpen, setProjMenuOpen] = useState(false);
  const [permMenuOpen, setPermMenuOpen] = useState(false);
  const [skillMenuOpen, setSkillMenuOpen] = useState(false);
  const [moreMenuOpen, setMoreMenuOpen] = useState(false);
  const [preset, setPreset] = useState<PresetId>("standard");
  const [presetMenuOpen, setPresetMenuOpen] = useState(false);
  const [clarify, setClarify] = useState<ClarifyState | null>(null);
  const [slashIdx, setSlashIdx] = useState(0);
  const [atIdx, setAtIdx] = useState(0);
  const [refFiles, setRefFiles] = useState<{ name: string; path: string }[]>([]);
  const refsLoadedRef = useRef(false);
  const mrRef = useRef<any>(null);
  const chunksRef = useRef<Blob[]>([]);

  const autoGrow = () => {
    const ta = taRef.current;
    if (!ta) return;
    ta.style.height = "auto";
    ta.style.height = Math.min(ta.scrollHeight, 240) + "px";
  };
  useEffect(autoGrow, [text]);

  // Phase 3: workbench "quote to chat" injects draft text into the composer.
  useEffect(() => {
    if (!draftRequest?.text) return;
    setText((prev) => (prev.trim() ? `${prev.replace(/\s+$/, "")}\n${draftRequest.text}` : draftRequest.text));
    setTimeout(() => { taRef.current?.focus(); }, 0);
  }, [draftRequest?.nonce, draftRequest?.text]);

  // Close any open dropdown on outside click.
  useEffect(() => {
    if (!modelMenuOpen && !projMenuOpen && !permMenuOpen && !skillMenuOpen && !moreMenuOpen && !presetMenuOpen) return;
    const onDocClick = (e: MouseEvent) => {
      const target = e.target as HTMLElement;
      if (!target.closest(".composer__chip-wrap")) {
        setModelMenuOpen(false);
        setProjMenuOpen(false);
        setPermMenuOpen(false);
        setSkillMenuOpen(false);
        setMoreMenuOpen(false);
        setPresetMenuOpen(false);
      }
    };
    document.addEventListener("mousedown", onDocClick);
    return () => document.removeEventListener("mousedown", onDocClick);
  }, [modelMenuOpen, projMenuOpen, permMenuOpen, skillMenuOpen, moreMenuOpen, presetMenuOpen]);

  // Esc closes any open dropdown (and the clarification card) consistently.
  useEffect(() => {
    const anyOpen = modelMenuOpen || projMenuOpen || permMenuOpen || skillMenuOpen || moreMenuOpen || presetMenuOpen || Boolean(clarify);
    if (!anyOpen) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      setModelMenuOpen(false);
      setProjMenuOpen(false);
      setPermMenuOpen(false);
      setSkillMenuOpen(false);
      setMoreMenuOpen(false);
      setPresetMenuOpen(false);
      setClarify(null);
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [modelMenuOpen, projMenuOpen, permMenuOpen, skillMenuOpen, moreMenuOpen, presetMenuOpen, clarify]);

  useLayoutEffect(() => {
    const el = scrollRef.current;
    if (el && stickRef.current) {
      el.scrollTop = el.scrollHeight;
    }
  }, [turns]);

  useEffect(
    () => () => {
      if (scrollRafRef.current !== null) cancelAnimationFrame(scrollRafRef.current);
    },
    []
  );

  const onScroll = () => {
    if (scrollRafRef.current !== null) return;
    scrollRafRef.current = requestAnimationFrame(() => {
      scrollRafRef.current = null;
      const el = scrollRef.current;
      if (!el) return;
      const atBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 80;
      stickRef.current = atBottom;
      setShowJump(!atBottom && turns.length > 0);
    });
  };

  const addFiles = async (files: File[]) => {
    const incoming = files.slice(0, 8);
    const next = await Promise.all(incoming.map(async (file) => {
      const id = `${file.name}-${file.size}-${file.lastModified}`;
      const isText = file.type.startsWith("text/") || TEXT_FILE_RE.test(file.name);
      let fileId: string | undefined;
      try {
        const uploaded = await uploadFile(file);
        fileId = uploaded.file_id;
      } catch (err: any) {
        toast(`上传失败（${file.name}）：${String(err?.message || err)}`, "err");
      }
      if (!isText) return { id, name: file.name, size: file.size, type: file.type || "文件", fileId };
      try {
        const raw = await file.text();
        const limit = 120_000;
        return { id, name: file.name, size: file.size, type: file.type || "文本", fileId, content: raw.slice(0, limit), truncated: raw.length > limit };
      } catch {
        return { id, name: file.name, size: file.size, type: file.type || "文本", fileId };
      }
    }));
    setAttachments((prev) => {
      const seen = new Set(prev.map((item) => item.id));
      return [...prev, ...next.filter((item) => !seen.has(item.id))];
    });
  };

  // ---- Phase 2: slash commands, @ references, presets, clarification ----
  const slashMatch = text.match(/^\/([^\s]*)$/);
  const slashItems = slashMatch
    ? SLASH_COMMANDS.filter((c) => {
        const q = slashMatch[1].toLowerCase();
        return !q || c.id.includes(q) || c.label.slice(1).toLowerCase().includes(q);
      })
    : [];
  const slashOpen = Boolean(slashMatch) && slashItems.length > 0;

  const atMatch = text.match(/(?:^|\s)@([^\s@]*)$/);
  const atQuery = atMatch ? atMatch[1].toLowerCase() : "";
  const atOpen = Boolean(atMatch);
  const atItems: { label: string; value: string; hint: string; icon: string }[] = [];
  if (atOpen) {
    for (const f of refFiles) {
      if (!atQuery || f.name.toLowerCase().includes(atQuery) || f.path.toLowerCase().includes(atQuery)) {
        atItems.push({ label: f.path, value: `@${f.path}`, hint: "文件", icon: "folder" });
      }
    }
    for (const p of projects) {
      if (!atQuery || p.toLowerCase().includes(atQuery)) {
        atItems.push({ label: p, value: `@项目:${p}`, hint: "项目", icon: "folderOpen" });
      }
    }
    for (const a of attachments) {
      if (!atQuery || a.name.toLowerCase().includes(atQuery)) {
        atItems.push({ label: a.name, value: `@附件:${a.name}`, hint: "附件", icon: "paperclip" });
      }
    }
    atItems.splice(8);
  }

  useEffect(() => {
    setSlashIdx(0);
    setAtIdx(0);
  }, [text]);

  useEffect(() => {
    if (!atOpen || refsLoadedRef.current) return;
    refsLoadedRef.current = true;
    getFsTree(folder || "", 2)
      .then((res) => {
        const out: { name: string; path: string }[] = [];
        flattenFiles(res.tree || [], res.root || "", out);
        setRefFiles(out);
      })
      .catch(() => {});
  }, [atOpen, folder]);

  const applySlash = (cmd: SlashCmd) => {
    setText("");
    setMoreMenuOpen(false);
    if (cmd.id === "plan") {
      onPermissionModeChange?.("plan");
      setText("请先制定执行计划，再开始执行：");
    } else if (cmd.id === "research") {
      setText("请对以下主题进行深度调研，并给出带来源引用的结论：");
    } else if (cmd.id === "summarize") {
      setText("请总结当前任务进度、已完成的产物与下一步建议。");
    } else if (cmd.id === "task") {
      onModeChange("task");
      toast("已切换到任务模式（可调用工具）", "info");
    } else if (cmd.id === "chat") {
      onModeChange("chat");
      toast("已切换到聊天模式（不调用工具）", "info");
    } else if (cmd.id === "skill") {
      setSkillMenuOpen(true);
    }
    setTimeout(() => taRef.current?.focus(), 0);
  };

  const applyAt = (item: { value: string }) => {
    setText((prev) => prev.replace(/(^|\s)@([^\s@]*)$/, (_m, pre: string) => `${pre}${item.value} `));
    setTimeout(() => taRef.current?.focus(), 0);
  };

  const openClarify = () => {
    const raw = text.trim();
    if (!raw) {
      toast("先输入任务目标，再点击「先澄清」", "info");
      taRef.current?.focus();
      return;
    }
    setClarify(clarifyOptionsFor(raw));
  };

  const applyPreset = (id: PresetId) => {
    setPreset(id);
    setPresetMenuOpen(false);
    if (id === "minimal") {
      onModeChange("chat");
    } else {
      onModeChange("task");
      onPermissionModeChange?.(id === "standard" ? "suggest" : "auto_edit");
    }
    toast(`已切换预设：${PRESETS.find((p) => p.id === id)?.label || "标准"}`, "info");
  };

  const attachmentPayloadContext = () => attachments.filter((file) => !file.fileId).map((file) => {
    if (!file.content) return `\n\n[附件：${file.name}，${file.type || "文件"}，${file.size} bytes]`;
    return `\n\n[附件：${file.name}]\n\n\`\`\`\n${file.content}${file.truncated ? "\n…（内容已截断）" : ""}\n\`\`\``;
  }).join("");

  const sendClarified = (choice?: string) => {
    if (!clarify) return;
    const payload = choice ? `${clarify.original}\n\n[澄清确认] ${choice}` : clarify.original;
    const fileIds = attachments.map((file) => file.fileId).filter((v): v is string => !!v);
    onSend(`${payload}${attachmentPayloadContext()}`, fileIds.length ? fileIds : undefined);
    setClarify(null);
    setText("");
    setAttachments([]);
    setTimeout(() => taRef.current?.focus(), 0);
  };

  const submit = () => {
    if ((!text.trim() && attachments.length === 0) || busy) return;
    const fileIds = attachments.map((file) => file.fileId).filter((v): v is string => !!v);
    // Fallback only for files that failed to upload; uploaded files are parsed by
    // the backend (W10) and must not be duplicated into the prompt.
    const attachmentContext = attachmentPayloadContext();
    onSend(`${text.trim() || "请分析我附加的文件。"}${attachmentContext}`, fileIds.length ? fileIds : undefined);
    setText("");
    setAttachments([]);
  };
  const onKey = (e: React.KeyboardEvent) => {
    if (slashOpen) {
      if (e.key === "ArrowDown") { e.preventDefault(); setSlashIdx((i) => Math.min(i + 1, slashItems.length - 1)); return; }
      if (e.key === "ArrowUp") { e.preventDefault(); setSlashIdx((i) => Math.max(i - 1, 0)); return; }
      if (e.key === "Enter" || e.key === "Tab") { e.preventDefault(); applySlash(slashItems[Math.min(slashIdx, slashItems.length - 1)]); return; }
      if (e.key === "Escape") { e.preventDefault(); setText(""); return; }
    }
    if (atOpen && atItems.length > 0) {
      if (e.key === "ArrowDown") { e.preventDefault(); setAtIdx((i) => Math.min(i + 1, atItems.length - 1)); return; }
      if (e.key === "ArrowUp") { e.preventDefault(); setAtIdx((i) => Math.max(i - 1, 0)); return; }
      if (e.key === "Enter" || e.key === "Tab") { e.preventDefault(); applyAt(atItems[Math.min(atIdx, atItems.length - 1)]); return; }
      if (e.key === "Escape") { e.preventDefault(); setText((prev) => prev.replace(/(^|\s)@([^\s@]*)$/, "$1")); return; }
    }
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      submit();
    }
  };

  const toggleMic = async () => {
    if (recording) {
      mrRef.current?.stop();
      return;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const MR = (window as any).MediaRecorder;
      if (!MR) {
        toast("当前环境不支持麦克风录音", "err");
        return;
      }
      const mr = new MR(stream);
      chunksRef.current = [];
      mr.ondataavailable = (e: any) => {
        if (e.data && e.data.size) chunksRef.current.push(e.data);
      };
      mr.onstop = async () => {
        stream.getTracks().forEach((t) => t.stop());
        setRecording(false);
        setAnalysing(true);
        try {
          const blob = new Blob(chunksRef.current, { type: mr.mimeType || "audio/webm" });
          const wav = await mediaBlobToWav(blob);
          const res = await transcribeVoice(wav);
          setText((t) => (t ? t + " " : "") + res.text.trim());
          taRef.current?.focus();
        } catch (e: any) {
          toast(`语音识别失败：${e?.message || e}`, "err");
        } finally {
          setAnalysing(false);
        }
      };
      mr.start();
      mrRef.current = mr;
      setRecording(true);
    } catch (e: any) {
      if (String(e?.name) === "NotAllowedError") {
        toast("麦克风权限被拒绝，请在系统设置中允许本应用使用麦克风。", "err");
      } else {
        toast(`无法访问麦克风：${e?.message || e}`, "err");
      }
    }
  };


  const scrollToBottom = () => {
    const el = scrollRef.current;
    if (el) {
      stickRef.current = true;
      el.scrollTo({ top: el.scrollHeight, behavior: "smooth" });
    }
    setShowJump(false);
  };

  const handleDrop = (e: React.DragEvent) => {
    e.preventDefault();
    setDragActive(false);
    if (e.dataTransfer.files.length) addFiles(Array.from(e.dataTransfer.files));
  };

  return (
    <section
      className={`chat${dragActive ? " is-dragging" : ""}`}
      onDragEnter={(e) => { e.preventDefault(); setDragActive(true); }}
      onDragOver={(e) => e.preventDefault()}
      onDragLeave={(e) => { if (!e.currentTarget.contains(e.relatedTarget as Node)) setDragActive(false); }}
      onDrop={handleDrop}
    >
      {dragActive && (
        <div className="chat__drop-overlay" aria-live="polite">
          <Icon name="download" size={20} />
          <strong>松开以添加文件</strong>
          <span>文本、代码和常见文档会作为任务上下文附加</span>
        </div>
      )}
      {/* Single, calm thread header: project breadcrumb + session title on the
          left, reading mode and workbench toggle on the right. */}
      <div className="chat__head">
        <span className="chat__workspace-icon"><Icon name="folder" size={15} /></span>
        <div className="chat__head-text">
          <div className="chat__crumb">
            <span className="chat__workspace-name">{project || "default"}</span>
            <span className="chat__workspace-divider">/</span>
            <span className="chat__title">{sessionTitleText}</span>
          </div>
          <div className="chat__sub">{mode === "task" ? "从意图到可交付结果" : "一起梳理想法，不调用工具"}</div>
        </div>
        <div className="topbar__spacer" />
        <div className="seg">
          <button type="button" className={mode === "task" ? "active" : ""} onClick={() => onModeChange("task")}>
            任务
          </button>
          <button type="button" className={mode === "chat" ? "active" : ""} onClick={() => onModeChange("chat")}>
            聊天
          </button>
        </div>
        <button
          type="button"
          className={`chat__panel-toggle${inspectorOpen ? " is-on" : ""}`}
          onClick={onToggleInspector}
          title={inspectorToggleLabel || (inspectorOpen ? "收起工作台" : "打开成果工作台")}
          aria-label={inspectorToggleLabel || (inspectorOpen ? "收起工作台" : "打开成果工作台")}
          aria-pressed={inspectorOpen}
        >
          <Icon name="panelRight" size={16} />
        </button>
      </div>

      <div className="messages" ref={scrollRef} onScroll={onScroll}>
        <div className="messages__inner">
          {turns.length === 0 ? (
            <div className="hero">
              <div className="hero__brand-lockup">
                <img src="/logo-mark-transparent.png" alt="Entelechy" className="logo-img hero__brand-mark" />
              </div>
              <div className="hero__greeting">{greeting}</div>
              {/* 纸面工坊标题；旧文案「今天想推进哪件事？」保留在 CHANGELOG / 历史版本中。 */}
              <h1 className="hero__title">
                今天想把哪件事做完？
              </h1>
              <p className="hero__sub">
                说清目标，或直接拖入文件。我会拆解步骤、调用工具，把可验收的成果交到你手上。
              </p>
              <div className="scene-caps" role="tablist" aria-label="场景模板">
                {SCENES.map((name) => (
                  <button
                    type="button"
                    key={name}
                    role="tab"
                    aria-selected={scene === name}
                    className={`scene-cap${scene === name ? " is-active" : ""}`}
                    onClick={() => setScene(name)}
                  >
                    {name}
                  </button>
                ))}
              </div>
              <div className="prompts">
                {PROMPTS.filter((p) => scene === "全部" || p.cat === scene).map((p) => (
                  <button
                    type="button"
                    key={p.b}
                    className="prompt"
                    title={p.s}
                    aria-label={`${p.b}：${p.s}`}
                    onClick={() => { setPreviewPrompt(null); onSend(p.prompt); }}
                    onMouseEnter={() => setPreviewPrompt(p.prompt)}
                    onMouseLeave={() => setPreviewPrompt((cur) => (cur === p.prompt ? null : cur))}
                    onFocus={() => setPreviewPrompt(p.prompt)}
                    onBlur={() => setPreviewPrompt((cur) => (cur === p.prompt ? null : cur))}
                  >
                    <span className="prompt__ic">
                      <Icon name={p.i} size={18} />
                    </span>
                    <span className="prompt__go" aria-hidden="true">
                      <Icon name="arrowRight" size={14} />
                    </span>
                    <span className="prompt__tx">
                      <b>{p.b}</b>
                      <span className="prompt__desc">{p.s}</span>
                      <span className="prompt__ex">{p.e}</span>
                    </span>
                  </button>
                ))}
              </div>
              {recentSessions.length > 0 && (
                <div className="hero-recent">
                  <div className="hero-recent__label">最近继续</div>
                  {recentSessions.slice(0, 2).map((s) => (
                    <button
                      type="button"
                      key={s.id}
                      className="hero-recent__row"
                      onClick={() => onOpenSession?.(s.id)}
                    >
                      <span className="hero-recent__main">
                        <b>{s.title || "未命名任务"}</b>
                        <em>{s.message_count ? `${s.message_count} 条消息 · ${fmtTime(s.updated_at)}` : fmtTime(s.updated_at)}</em>
                      </span>
                      <span className="hero-recent__go" aria-hidden="true"><Icon name="arrowRight" size={14} /></span>
                    </button>
                  ))}
                </div>
              )}
            </div>
          ) : (
            <>
              {hiddenTurns > 0 && (
                <button
                  type="button"
                  className="load-earlier"
                  onClick={() => setVisibleLimit((n) => n + 60)}
                >
                  {tf("chat.loadEarlier", { count: String(hiddenTurns) })}
                </button>
              )}
              {visibleTurns.map((t) => (
                <Message
                  key={t.id}
                  turn={t}
                  bgTasks={bgTasks}
                  onCancelBgTask={onCancelBgTask}
                  onPauseBgTask={onPauseBgTask}
                  onResumeBgTask={onResumeBgTask}
                  onRetryBgTask={onRetryBgTask}
                  onApprovePermission={onApprovePermission}
                  onOpenBrowser={onOpenBrowser}
                  onOpenArtifacts={onOpenArtifacts}
                  onRetry={onRetryLast}
                  onOpenSettings={onOpenSettings}
                  apiBase={apiBase}
                />
              ))}
            </>
          )}
        </div>
        {showJump && (
          <button type="button" className="scrollbtn" onClick={scrollToBottom}>
            <Icon name="arrowDown" size={14} /> 回到最新
          </button>
        )}
      </div>

      <div className="composer">
        {needsSetup && !setupDismissed && (
          <div className="setup-banner" role="status" aria-label={t("chat.setup.aria")}>
            <span className="setup-banner__ic" aria-hidden="true"><Icon name="lock" size={15} /></span>
            <span className="setup-banner__copy">
              <strong>{t("setup.banner.title")}</strong>
              <span>{t("setup.banner.desc")}</span>
            </span>
            <button type="button" className="btn primary setup-banner__action" onClick={onOpenSettings}>
              {t("setup.banner.action")}
            </button>
            <button type="button" className="setup-banner__dismiss" aria-label={t("setup.banner.dismiss")} title={t("setup.banner.dismiss")} onClick={onDismissSetup}>
              <Icon name="x" size={13} />
            </button>
          </div>
        )}
        <div className="composer__box">
          {attachments.length > 0 && (
            <div className="composer__attachments" aria-label="已添加附件">
              {attachments.map((file) => (
                <div className="attachment-chip" key={file.id}>
                  <Icon name="paperclip" size={13} />
                  <span title={file.name}>{file.name}</span>
                  <button type="button" onClick={() => setAttachments((prev) => prev.filter((item) => item.id !== file.id))} title={`移除 ${file.name}`} aria-label={`移除 ${file.name}`}>
                    <Icon name="x" size={12} />
                  </button>
                </div>
              ))}
            </div>
          )}
          {clarify && (
            <div className="clarify-card" role="dialog" aria-label="发送前澄清">
              <div className="clarify-card__head">
                <span className="clarify-card__ic"><Icon name="sparkles" size={14} /></span>
                <div>
                  <strong>开始前先确认</strong>
                  <p>{clarify.question}</p>
                </div>
                <button type="button" className="clarify-card__close" aria-label="关闭澄清" title="关闭" onClick={() => setClarify(null)}>
                  <Icon name="x" size={13} />
                </button>
              </div>
              <div className="clarify-card__goal">任务：{clarify.original}</div>
              <div className="clarify-card__options">
                {clarify.options.map((opt) => (
                  <button type="button" key={opt} className="clarify-option" onClick={() => sendClarified(opt)}>
                    {opt}
                  </button>
                ))}
              </div>
              <div className="clarify-card__foot">
                <button type="button" className="chip" onClick={() => sendClarified()}>跳过确认，直接执行</button>
              </div>
            </div>
          )}
          {slashOpen && (
            <div className="composer__popover composer__popover--slash" role="listbox" aria-label="指令">
              <div className="composer__menu-label">指令</div>
              {slashItems.map((cmd, i) => (
                <button
                  type="button"
                  key={cmd.id}
                  role="option"
                  aria-selected={i === Math.min(slashIdx, slashItems.length - 1)}
                  className={`composer__menu-item${i === Math.min(slashIdx, slashItems.length - 1) ? " is-selected" : ""}`}
                  onMouseEnter={() => setSlashIdx(i)}
                  onClick={() => applySlash(cmd)}
                >
                  <code>{cmd.label}</code>
                  <span className="composer__menu-desc">{cmd.desc}</span>
                </button>
              ))}
            </div>
          )}
          {atOpen && atItems.length > 0 && (
            <div className="composer__popover composer__popover--at" role="listbox" aria-label="引用">
              <div className="composer__menu-label">引用文件 / 项目 / 附件</div>
              {atItems.map((item, i) => (
                <button
                  type="button"
                  key={`${item.hint}-${item.label}`}
                  role="option"
                  aria-selected={i === Math.min(atIdx, atItems.length - 1)}
                  className={`composer__menu-item${i === Math.min(atIdx, atItems.length - 1) ? " is-selected" : ""}`}
                  onMouseEnter={() => setAtIdx(i)}
                  onClick={() => applyAt(item)}
                >
                  <Icon name={item.icon} size={13} />
                  <span>{item.label}</span>
                  <span className="composer__menu-desc">{item.hint}</span>
                </button>
              ))}
            </div>
          )}
          <div className="composer__inner">
            <input ref={fileInputRef} className="composer__file-input" type="file" multiple onChange={(e) => { if (e.target.files) addFiles(Array.from(e.target.files)); e.currentTarget.value = ""; }} />
            <div className="composer__row">
              <button className="composer__attach" type="button" onClick={() => fileInputRef.current?.click()} title="添加文件">
                <Icon name="plus" size={18} />
              </button>
              <textarea
                ref={taRef}
                value={text}
                onChange={(e) => setText(e.target.value)}
                onKeyDown={onKey}
                onPaste={(e) => { if (e.clipboardData.files.length) { e.preventDefault(); addFiles(Array.from(e.clipboardData.files)); } }}
                placeholder={previewPrompt ? `示例指令：${previewPrompt}` : "发消息或创建任务... / 使用技能 @ 添加资料"}
                rows={1}
              />
              <button type="button"
                className={`composer__mic${recording ? " recording" : ""}${analysing ? " analysing" : ""}`}
                onClick={toggleMic}
                disabled={busy || analysing}
                title={recording ? "停止录音" : analysing ? "识别中…" : "语音输入"}
              >
                <Icon name={recording ? "micOff" : "mic"} size={18} />
                {recording && <span className="composer__mic-dot" />}
              </button>
              {busy ? (
                <>
                  {canPauseRun && onPauseRun && (
                    <button className="composer__stop composer__pause" type="button" onClick={onPauseRun} title="暂停任务（安全提交点生效）">
                      <Icon name="pause" size={14} />
                    </button>
                  )}
                  <button type="button" className="composer__stop" onClick={onStop} title={t("chat.stopTitle")}>
                    <Icon name="stop" size={15} />
                  </button>
                </>
              ) : runPaused && onResumeRun ? (
                <button className="composer__send composer__resume" type="button" onClick={onResumeRun} title="恢复任务（沿用同一 Run）">
                  <Icon name="play" size={16} />
                </button>
              ) : (
                <button type="button" className="composer__send" onClick={submit} disabled={!text.trim() && attachments.length === 0} title="发送 (Enter)">
                  <Icon name="send" size={18} />
                </button>
              )}
            </div>
            <div className="composer__toolbar" aria-label="任务上下文">
              {/* 项目选择 */}
              <div className="composer__chip-wrap">
                <button
                  className="composer__chip"
                  type="button"
                  onClick={() => { setProjMenuOpen((o) => !o); setPermMenuOpen(false); setSkillMenuOpen(false); setModelMenuOpen(false); setMoreMenuOpen(false); }}
                  title="选择项目"
                >
                  <Icon name="folderOpen" size={14} />
                  <span>{turns.length > 0 ? (project || "项目") : "项目"}</span>
                  <Icon name="chevronRight" size={11} />
                </button>
                {projMenuOpen && (
                  <div className="composer__menu">
                    <div className="composer__menu-label">项目</div>
                    {projects.length === 0 && <div className="composer__menu-empty">暂无项目</div>}
                    {projects.map((p) => (
                      <button type="button"
                        key={p}
                        className={`composer__menu-item${p === project ? " is-selected" : ""}`}
                        onClick={() => { onSelectProject?.(p); setProjMenuOpen(false); }}
                      >
                        <Icon name="folderOpen" size={13} />
                        <span>{p}</span>
                        {p === project && <Icon name="check" size={13} />}
                      </button>
                    ))}
                    <div className="composer__menu-sep" />
                    <button type="button" className="composer__menu-item" onClick={() => { setProjMenuOpen(false); onChooseFolder?.(); }}>
                      <Icon name="plus" size={13} />
                      <span>选择本地文件夹…</span>
                    </button>
                  </div>
                )}
              </div>

              {/* 权限模式 */}
              <div className="composer__chip-wrap">
                <button
                  className={`composer__chip${permissionMode === "full_auto" ? " is-warn" : ""}`}
                  type="button"
                  onClick={() => { setPermMenuOpen((o) => !o); setProjMenuOpen(false); setSkillMenuOpen(false); setModelMenuOpen(false); setMoreMenuOpen(false); }}
                  title={t("status.perm.mode")}
                >
                  <Icon name={permissionMode === "full_auto" ? "shieldAlert" : "shield"} size={14} />
                  <span>
                    {permissionMode === "full_auto" ? t("perm.mode.fullAuto") : permissionMode === "auto_edit" ? t("perm.mode.autoEdit") : permissionMode === "plan" ? t("perm.mode.plan") : t("perm.mode.suggest")}
                  </span>
                  <Icon name="chevronRight" size={11} />
                </button>
                {permMenuOpen && (
                  <div className="composer__menu">
                    <div className="composer__menu-label">{t("status.perm.mode")}</div>
                    <button type="button"
                      className={`composer__menu-item${permissionMode === "suggest" ? " is-selected" : ""}`}
                      onClick={() => { onPermissionModeChange?.("suggest"); setPermMenuOpen(false); }}
                    >
                      <Icon name="shieldAlert" size={13} />
                      <span>{t("perm.mode.suggest")}</span>
                      <span className="composer__menu-desc">{t("perm.mode.suggestDesc")}</span>
                    </button>
                    <button type="button"
                      className={`composer__menu-item${permissionMode === "auto_edit" ? " is-selected" : ""}`}
                      onClick={() => { onPermissionModeChange?.("auto_edit"); setPermMenuOpen(false); }}
                    >
                      <Icon name="shieldCheck" size={13} />
                      <span>{t("perm.mode.autoEdit")}</span>
                      <span className="composer__menu-desc">{t("perm.mode.autoEditDesc")}</span>
                    </button>
                    <button type="button"
                      className={`composer__menu-item composer__menu-item--danger${permissionMode === "full_auto" ? " is-selected" : ""}`}
                      onClick={() => { onPermissionModeChange?.("full_auto"); setPermMenuOpen(false); }}
                    >
                      <Icon name="shieldFull" size={13} />
                      <span>{t("perm.mode.fullAuto")}</span>
                      <span className="composer__menu-desc">{t("perm.mode.fullAutoDesc")}</span>
                    </button>
                    <button type="button"
                      className={`composer__menu-item${permissionMode === "plan" ? " is-selected" : ""}`}
                      onClick={() => { onPermissionModeChange?.("plan"); setPermMenuOpen(false); }}
                    >
                      <Icon name="plan" size={13} />
                      <span>{t("perm.mode.plan")}</span>
                      <span className="composer__menu-desc">{t("perm.mode.planDesc")}</span>
                    </button>
                    {(sandbox && typeof sandbox.available === "boolean" || workspaceTrust) && (
                      <div className="composer__menu-note">
                        {sandbox && typeof sandbox.available === "boolean" && (
                          <span>
                            {t("perm.sandbox.label")}：
                            {sandbox.available && !sandbox.degraded
                              ? tf("perm.sandbox.available", { backend: sandbox.backend || "seatbelt" })
                              : sandbox.degraded
                                ? tf("perm.sandbox.degraded", { reason: sandbox.reason || "—" })
                                : tf("perm.sandbox.unavailable", { reason: sandbox.reason || "—" })}
                          </span>
                        )}
                        {workspaceTrust && (
                          <span>
                            {t("perm.workspace.label")}：{workspaceTrust.trusted ? t("perm.workspace.trusted") : t("perm.workspace.untrusted")}
                          </span>
                        )}
                      </div>
                    )}
                  </div>
                )}
              </div>

              {/* 模式预设 */}
              <div className="composer__chip-wrap">
                <button
                  className="composer__chip composer__chip--preset"
                  type="button"
                  onClick={() => { setPresetMenuOpen((o) => !o); setProjMenuOpen(false); setPermMenuOpen(false); setSkillMenuOpen(false); setModelMenuOpen(false); setMoreMenuOpen(false); }}
                  title="任务模式预设"
                >
                  <Icon name="sliders" size={14} />
                  <span>{PRESETS.find((p) => p.id === preset)?.label || "标准"}</span>
                  <Icon name="chevronRight" size={11} />
                </button>
                {presetMenuOpen && (
                  <div className="composer__menu">
                    <div className="composer__menu-label">模式预设</div>
                    {PRESETS.map((item) => (
                      <button
                        type="button"
                        key={item.id}
                        className={`composer__menu-item${preset === item.id ? " is-selected" : ""}`}
                        onClick={() => applyPreset(item.id)}
                      >
                        <Icon name={item.id === "code" ? "code" : item.id === "research" ? "search" : item.id === "minimal" ? "message" : "zap"} size={13} />
                        <span>{item.label}</span>
                        <span className="composer__menu-desc">{item.desc}</span>
                      </button>
                    ))}
                  </div>
                )}
              </div>

              {/* 先澄清 */}
              <button
                type="button"
                className="composer__chip composer__chip--clarify"
                onClick={openClarify}
                title="发送前先确认推进方式"
              >
                <Icon name="sparkles" size={13} />
                <span>先澄清</span>
              </button>

              {/* 技能选择 */}
              <div className="composer__chip-wrap">
                <button
                  className="composer__chip"
                  type="button"
                  onClick={() => { setSkillMenuOpen((o) => !o); setProjMenuOpen(false); setPermMenuOpen(false); setModelMenuOpen(false); setMoreMenuOpen(false); }}
                  title="选择技能"
                >
                  <Icon name="sparkles" size={14} />
                  <span>技能</span>
                  <Icon name="chevronRight" size={11} />
                </button>
                {skillMenuOpen && (
                  <div className="composer__menu">
                    <div className="composer__menu-label">技能 & 连接器</div>
                    {skills.length === 0 && <div className="composer__menu-empty">暂无已安装技能</div>}
                    {skills.slice(0, 10).map((s) => (
                      <button type="button"
                        key={s.name}
                        className="composer__menu-item"
                        onClick={() => { onUseSkill?.(s.name); setSkillMenuOpen(false); }}
                      >
                        <Icon name="sparkles" size={13} />
                        <span>{s.name}</span>
                        <span className="composer__menu-desc">{s.use_count} 次使用</span>
                      </button>
                    ))}
                    <div className="composer__menu-sep" />
                    <button type="button" className="composer__menu-item" onClick={() => { setSkillMenuOpen(false); onOpenSkills?.(); }}>
                      <Icon name="grid" size={13} />
                      <span>管理所有技能…</span>
                    </button>
                  </div>
                )}
              </div>

              {/* 更多 */}
              <div className="composer__chip-wrap">
                <button
                  className="composer__chip"
                  type="button"
                  onClick={() => { setMoreMenuOpen((o) => !o); setProjMenuOpen(false); setPermMenuOpen(false); setSkillMenuOpen(false); setModelMenuOpen(false); }}
                  title="更多选项"
                >
                  <Icon name="more" size={16} />
                </button>
                {moreMenuOpen && (
                  <div className="composer__menu">
                    <div className="composer__menu-label">更多</div>
                    <button type="button"
                      className={`composer__menu-item${mode === "task" ? " is-selected" : ""}`}
                      onClick={() => { onModeChange(mode === "task" ? "chat" : "task"); setMoreMenuOpen(false); }}
                    >
                      <Icon name="briefcase" size={13} />
                      <span>{mode === "task" ? "任务模式" : "聊天模式"}</span>
                      <span className="composer__menu-desc">{mode === "task" ? "可调用工具" : "不调用工具"}</span>
                    </button>
                    <button type="button" className="composer__menu-item" onClick={() => { setMoreMenuOpen(false); onOpenSkills?.(); }}>
                      <Icon name="grid" size={13} />
                      <span>{t("cap.title")}</span>
                    </button>
                  </div>
                )}
              </div>

              <span className="composer__toolbar-spacer" />

              {/* 模型选择 */}
              <div className="composer__chip-wrap">
                <button type="button" className={`composer__chip composer__chip--model${modelUnavailable ? " is-warn" : ""}`} onClick={() => { setModelMenuOpen((open) => !open); setProjMenuOpen(false); setPermMenuOpen(false); setSkillMenuOpen(false); setMoreMenuOpen(false); }} title={modelUnavailable ? t("model.menu.configureFirst") : t("topbar.model.switch")}>
                  <span className={`composer__model-dot${modelUnavailable ? " is-warn" : ""}`} />
                  <span>{model ? (modelUnavailable ? `${model.model} · ${t("model.status.unconfigured")}` : model.model) : t("setup.model.unconfigured")}</span>
                  <Icon name="chevronRight" size={11} />
                </button>
                {modelMenuOpen && (
                  <div className="composer__menu composer__menu--right">
                    {modelUnavailable && (
                      <div className="composer__menu-note composer__menu-note--warn">
                        <span>{t("model.menu.configureFirst")}</span>
                        <button type="button" className="chip chip--primary" onClick={() => { setModelMenuOpen(false); onOpenSettings?.(); }}>{t("model.action.configure")}</button>
                      </div>
                    )}
                    {models.length === 0 && <div className="composer__menu-empty">{t("topbar.model.noBackend")}</div>}
                    {models.map((group) => {
                      const configured = group.has_key !== false;
                      return (
                        <div key={group.provider}>
                          <div className="composer__menu-group">
                            <span>{group.label}</span>
                            <span className={`model-provider-state${configured ? " is-on" : " is-off"}`}>
                              {configured ? t("model.menu.providerConfigured") : t("model.menu.providerUnconfigured")}
                            </span>
                          </div>
                          {group.models.map((m) => {
                            const active = model?.provider === group.provider && model.model === m;
                            return (
                              <button
                                type="button"
                                key={m}
                                className={`composer__menu-item${active ? " is-selected" : ""}${configured ? "" : " is-unavailable"}`}
                                onClick={() => {
                                  if (!configured) {
                                    setModelMenuOpen(false);
                                    onOpenSettings?.();
                                    return;
                                  }
                                  onSelectModel(group.provider, m);
                                  setModelMenuOpen(false);
                                }}
                              >
                                <span>{m}</span>
                                <span className="model-caps">
                                  {modelCapabilityKeys(m).map((k) => <span className="model-cap" key={k}>{t(k)}</span>)}
                                </span>
                                {!configured
                                  ? <span className="model-configure">{t("model.action.configure")}</span>
                                  : active && <Icon name="check" size={13} />}
                              </button>
                            );
                          })}
                        </div>
                      );
                    })}
                  </div>
                )}
              </div>
            </div>
          </div>
          <div className="composer__meta">
            <span className="composer__mode"><Icon name={mode === "task" ? "zap" : "message"} size={11} /> {mode === "task" ? "任务模式 · 可调用工具" : "聊天模式 · 不调用工具"}</span>
            <span className="composer__hint">
            <span><span className="kbd">Enter</span> 发送</span>
            <span><span className="kbd">⇧ Enter</span> 换行</span>
            <span><span className="kbd">⌘K</span> 命令面板</span>
            </span>
          </div>
        </div>
      </div>
    </section>
  );
}
