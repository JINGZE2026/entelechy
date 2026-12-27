import { useState, type ReactNode } from "react";
import { Icon } from "../lib/icons";
import { CapabilityGlyph } from "./capabilityGlyphs";
import { t, zhCN, type StringKey } from "../i18n/strings";
import type { CapabilityField, CapabilityValue } from "../api";

export type ToastPayload = { ok: boolean; text: string };
export type Notify = (payload: ToastPayload) => void;

/** 内置技能的本地化标题/描述（非内置技能直接展示清单里的名称与描述）。 */
export const BUILTIN_SKILL_KEYS: Record<string, { title: StringKey; desc: StringKey }> = {
  browser_automation: { title: "cap.skill.browser_automation.title", desc: "cap.skill.browser_automation.desc" },
  code_analysis: { title: "cap.skill.code_analysis.title", desc: "cap.skill.code_analysis.desc" },
  data_processing: { title: "cap.skill.data_processing.title", desc: "cap.skill.data_processing.desc" },
  deep_reasoning: { title: "cap.skill.deep_reasoning.title", desc: "cap.skill.deep_reasoning.desc" },
  document_processing: { title: "cap.skill.document_processing.title", desc: "cap.skill.document_processing.desc" },
  file_generation: { title: "cap.skill.file_generation.title", desc: "cap.skill.file_generation.desc" },
  human_approval: { title: "cap.skill.human_approval.title", desc: "cap.skill.human_approval.desc" },
  mcp_tools: { title: "cap.skill.mcp_tools.title", desc: "cap.skill.mcp_tools.desc" },
  model_routing: { title: "cap.skill.model_routing.title", desc: "cap.skill.model_routing.desc" },
  multi_agent: { title: "cap.skill.multi_agent.title", desc: "cap.skill.multi_agent.desc" },
  notification: { title: "cap.skill.notification.title", desc: "cap.skill.notification.desc" },
  rag_qa: { title: "cap.skill.rag_qa.title", desc: "cap.skill.rag_qa.desc" },
  scheduling: { title: "cap.skill.scheduling.title", desc: "cap.skill.scheduling.desc" },
  task_planning: { title: "cap.skill.task_planning.title", desc: "cap.skill.task_planning.desc" },
  web_research: { title: "cap.skill.web_research.title", desc: "cap.skill.web_research.desc" },
  workflow_design: { title: "cap.skill.workflow_design.title", desc: "cap.skill.workflow_design.desc" },
};

export function skillDisplay(
  name: string,
  source: string,
  description?: string
): { title: string; desc: string } {
  const keys = source === "builtin" ? BUILTIN_SKILL_KEYS[name] : undefined;
  if (keys) return { title: t(keys.title), desc: t(keys.desc) };
  return { title: name, desc: description || t("cap.detail.noDesc") };
}

/** Translate a backend-provided i18n key, falling back to the raw key. */
export function tk(key: string | null | undefined): string {
  if (!key) return "";
  return key in zhCN ? t(key as StringKey) : key;
}

export function errorMessage(err: unknown): string {
  if (err instanceof Error && err.message) return err.message;
  return String(err ?? "");
}

/** Compare two field values, treating numeric strings and numbers as equal. */
export function sameValue(field: CapabilityField, a: CapabilityValue | undefined, b: CapabilityValue | undefined): boolean {
  if (field.kind === "number") {
    const na = Number(a);
    const nb = Number(b);
    if (String(a ?? "").trim() !== "" && String(b ?? "").trim() !== "" && Number.isFinite(na) && Number.isFinite(nb)) {
      return na === nb;
    }
  }
  return String(a ?? "") === String(b ?? "");
}

export type IconTone = "blue" | "cyan" | "violet" | "amber" | "emerald" | "indigo" | "rose" | "teal" | "slate";

export interface CapabilityVisual {
  icon: string;
  tone: IconTone;
}

const KIND_VISUALS: Record<string, CapabilityVisual> = {
  profile: { icon: "sliders", tone: "blue" },
  browser: { icon: "browser", tone: "cyan" },
  computer: { icon: "desktop", tone: "violet" },
  mcp: { icon: "connector", tone: "amber" },
  gateway: { icon: "gateway", tone: "emerald" },
  skill: { icon: "plugin", tone: "indigo" },
};

const PROFILE_VISUALS: Record<string, CapabilityVisual> = {
  core: { icon: "zap", tone: "blue" },
  office: { icon: "briefcase", tone: "teal" },
  coding: { icon: "code", tone: "indigo" },
  web: { icon: "globe", tone: "cyan" },
  computer: { icon: "desktop", tone: "violet" },
  experimental: { icon: "sparkles", tone: "amber" },
  admin: { icon: "shieldCheck", tone: "rose" },
  all: { icon: "layers", tone: "slate" },
};

const GATEWAY_VISUALS: Record<string, CapabilityVisual> = {
  ilink: { icon: "chat", tone: "emerald" },
  wecom: { icon: "chat", tone: "emerald" },
  feishu: { icon: "chat", tone: "emerald" },
  dingtalk: { icon: "bell", tone: "amber" },
  qq: { icon: "agent", tone: "violet" },
};

const SKILL_RULES: [RegExp, CapabilityVisual][] = [
  [/ppt|slide|幻灯|演示/i, { icon: "slide", tone: "rose" }],
  [/excel|sheet|表格|spreadsheet/i, { icon: "sheet", tone: "emerald" }],
  [/video|视频|剪辑/i, { icon: "video", tone: "rose" }],
  [/image|图片|设计|design|media|海报/i, { icon: "image", tone: "violet" }],
  [/doc|文档|写作|writing|summary|摘要|report|报告/i, { icon: "doc", tone: "blue" }],
  [/data|数据|analysis|分析|chart|图表/i, { icon: "chart", tone: "teal" }],
  [/code|编程|develop|repo|git|代码/i, { icon: "code", tone: "indigo" }],
  [/web|browser|search|搜索|research|研究|浏览/i, { icon: "globe", tone: "cyan" }],
  [/rag|qa|knowledge|知识|问答/i, { icon: "doc", tone: "blue" }],
  [/schedul|calendar|定时|排期/i, { icon: "calendar", tone: "blue" }],
  [/task|plan|workflow|计划|规划|流程/i, { icon: "calendar", tone: "blue" }],
  [/notif|message|greeting|通知|问候|消息/i, { icon: "bell", tone: "amber" }],
  [/file|artifact|generation|生成/i, { icon: "doc", tone: "blue" }],
  [/agent|multi|智能体/i, { icon: "agent", tone: "violet" }],
  [/model|routing|模型/i, { icon: "model", tone: "slate" }],
  [/approval|human|审批/i, { icon: "shieldCheck", tone: "rose" }],
  [/mcp/i, { icon: "connector", tone: "amber" }],
];

/** Pick a semantic glyph + gradient tone for one inventory row. */
export function itemVisual(item: {
  kind: string;
  short?: string;
  meta?: Record<string, unknown> | null;
}): CapabilityVisual {
  const short = String(item.short || "");
  if (item.kind === "profile") return PROFILE_VISUALS[short] || KIND_VISUALS.profile;
  if (item.kind === "gateway") return GATEWAY_VISUALS[short] || KIND_VISUALS.gateway;
  if (item.kind === "skill") {
    const label = String(item.meta?.label || "");
    const haystack = `${short} ${label}`;
    for (const [pattern, visual] of SKILL_RULES) {
      if (pattern.test(haystack)) return visual;
    }
    return KIND_VISUALS.skill;
  }
  return KIND_VISUALS[item.kind] || { icon: "layers", tone: "slate" };
}

/** White bordered tile with a hand-drawn two-tone glyph — the installed-page signature. */
export function CapabilityIcon({
  icon,
  tone = "blue",
  size = 26,
  kind,
}: {
  icon: string;
  tone?: IconTone;
  size?: number;
  kind?: string;
}) {
  return (
    <span className="capability-icon" data-tone={tone} data-kind={kind}>
      <CapabilityGlyph name={icon} size={size} />
    </span>
  );
}

interface ActionCardProps {
  icon: string;
  title: string;
  desc: string;
  kind?: string;
  /** Gradient tone override; defaults from the row kind. */
  tone?: IconTone;
  /** Stable hook used by tests to target one collapsible row. */
  action?: string;
  /** Compact status text shown at the right edge of the row. */
  summary?: ReactNode;
  defaultOpen?: boolean;
  children: ReactNode;
}

/** Stable tint bucket (0-5) for monogram tiles of skills and connectors. */
export function toneFor(seed: string): number {
  let hash = 0;
  for (let i = 0; i < seed.length; i += 1) {
    hash = (hash * 31 + seed.charCodeAt(i)) % 9973;
  }
  return hash % 6;
}

/** Non-editable capability row: a flat collapsible integration with direct actions. */
export function ActionCard({
  icon,
  title,
  desc,
  kind = "skill",
  tone,
  action,
  summary,
  defaultOpen = false,
  children,
}: ActionCardProps) {
  const [open, setOpen] = useState(defaultOpen);
  return (
    <article className={`capability-row-card capability-act${open ? " is-open" : ""}`} data-action={action}>
      <button
        type="button"
        className="capability-card__hit"
        onClick={() => setOpen((value) => !value)}
        aria-expanded={open}
      >
        <CapabilityIcon icon={icon} tone={tone || KIND_VISUALS[kind]?.tone || "indigo"} kind={kind} size={26} />
        <span className="capability-card__main">
          <span className="capability-card__title">
            <strong>{title}</strong>
          </span>
          <span className="capability-card__desc">{desc}</span>
        </span>
        {summary ? <span className="capability-act__status">{summary}</span> : null}
        <span className="capability-inv__chevron">
          <Icon name={open ? "chevronUp" : "chevronDown"} size={16} />
        </span>
      </button>
      {open && <div className="capability-act__body">{children}</div>}
    </article>
  );
}
