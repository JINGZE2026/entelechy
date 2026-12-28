import { useEffect, useRef, useState } from "react";
import { Icon } from "../lib/icons";
import { t, tf, useLocale } from "../i18n/strings";
import { approvalActionLabel, approvalImpact, buildActivity, type ActivityGroup, type ActivityRow } from "../lib/activity";
import CodeToolCard from "./CodeToolCard";
import BrowserToolCard from "./BrowserToolCard";
import ComputerToolCard from "./ComputerToolCard";
import MediaToolCard from "./MediaToolCard";
import DocumentToolCard from "./DocumentToolCard";
import type { Turn } from "../types";

type TurnAuth = NonNullable<Turn["authorization"]>;
type Decision = "allowed_once" | "allowed_project" | "denied";

const APPROVAL_STATUS: Record<TurnAuth["status"], { key: "act.approval.pending" | "act.approval.approved" | "act.approval.denied" | "act.approval.expired" | "act.approval.review"; icon: string }> = {
  pending: { key: "act.approval.pending", icon: "shield" },
  approved: { key: "act.approval.approved", icon: "shieldCheck" },
  denied: { key: "act.approval.denied", icon: "shieldAlert" },
  expired: { key: "act.approval.expired", icon: "clock" },
  needs_review: { key: "act.approval.review", icon: "shieldAlert" },
};

export function ApprovalCard({
  authorization,
  actionLabel,
  onApprove,
  onNotify,
  notifying,
  selected,
  onToggleSelect,
  compact,
}: {
  authorization: TurnAuth;
  actionLabel?: string;
  onApprove?: (authorization: TurnAuth, decision: Decision) => void;
  onNotify?: (authorization: TurnAuth) => void;
  notifying?: boolean;
  selected?: boolean;
  onToggleSelect?: (checked: boolean) => void;
  compact?: boolean;
}) {
  useLocale();
  const [showArgs, setShowArgs] = useState(false);
  const cardRef = useRef<HTMLDivElement>(null);
  const meta = APPROVAL_STATUS[authorization.status] || APPROVAL_STATUS.pending;
  const pending = authorization.status === "pending";
  const label = actionLabel || approvalActionLabel(authorization.tool, authorization.arguments);
  const impact = approvalImpact(authorization.tool, authorization.arguments);
  const preview = authorization.preview || null;
  const riskLevel = preview?.risk?.level || "medium";
  const riskKey = riskLevel === "high" ? "act.approval.risk.high" : riskLevel === "low" ? "act.approval.risk.low" : "act.approval.risk.medium";
  const diffLines = preview?.diff?.unified ? preview.diff.unified.split("\n") : [];
  const previewDetails = preview?.details && Object.keys(preview.details).length > 0
    ? JSON.stringify(preview.details, null, 2)
    : "";
  const argsJson = authorization.arguments && Object.keys(authorization.arguments).length > 0
    ? JSON.stringify(authorization.arguments, null, 2)
    : "";
  const hasDetails = Boolean(argsJson || diffLines.length > 0 || previewDetails);
  // 审批卡出现/恢复为待确认时自动滚入视野，避免埋在长执行流底部被错过。
  useEffect(() => {
    if (!pending) return;
    const timer = window.setTimeout(() => {
      const reduce = typeof window.matchMedia === "function"
        && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
      cardRef.current?.scrollIntoView({ behavior: reduce ? "auto" : "smooth", block: "center" });
    }, 140);
    return () => window.clearTimeout(timer);
  }, [pending, authorization.request_id]);
  return (
    <div
      ref={cardRef}
      className={`approval-inline approval-inline--${authorization.status}${compact ? " approval-inline--compact" : ""}`}
      role="group"
      aria-label={tf("act.approval.needConfirm", { action: label })}
      data-approval-id={authorization.request_id || undefined}
    >
      <div className="approval-inline__head">
        {pending && authorization.request_id && onToggleSelect && (
          <input
            type="checkbox"
            className="approval-inline__select"
            checked={Boolean(selected)}
            onChange={(e) => onToggleSelect(e.target.checked)}
            aria-label={tf("act.approval.select", { action: label })}
          />
        )}
        <span className="approval-inline__ic" aria-hidden="true"><Icon name={meta.icon} size={14} /></span>
        <span className="approval-inline__status">{t(meta.key)}</span>
        <span className="approval-inline__action" title={label}>{label}</span>
        {preview && <span className={`approval-risk approval-risk--${riskLevel}`}>{t(riskKey)}</span>}
        {hasDetails && (
          <button type="button" className="approval-inline__toggle" aria-expanded={showArgs} onClick={() => setShowArgs((v) => !v)}>
            {t("act.approval.details")}
            <Icon name={showArgs ? "chevronUp" : "chevronDown"} size={12} />
          </button>
        )}
      </div>
      <div className="approval-inline__impact">{preview?.summary || impact}</div>
      {preview?.risk?.reason && <div className="approval-inline__risk-reason">{preview.risk.reason}</div>}
      {showArgs && (
        <div className="approval-preview">
          {diffLines.length > 0 && (
            <div className="approval-diff">
              <div className="approval-diff__meta">
                {tf("act.approval.diffMeta", {
                  added: String(preview?.diff?.added_lines ?? 0),
                  removed: String(preview?.diff?.removed_lines ?? 0),
                })}
                {preview?.diff?.truncated ? ` · ${t("act.approval.truncated")}` : ""}
              </div>
              <pre className="approval-diff__body" aria-label={t("act.approval.diffAria")}>
                {diffLines.map((line, i) => {
                  const cls = line.startsWith("+") && !line.startsWith("+++") ? "is-add"
                    : line.startsWith("-") && !line.startsWith("---") ? "is-del"
                      : line.startsWith("@@") ? "is-hunk" : "";
                  return <span key={i} className={`approval-diff__line ${cls}`}>{line || " "}{"\n"}</span>;
                })}
              </pre>
            </div>
          )}
          {previewDetails && <pre className="approval-inline__args">{previewDetails}</pre>}
          {argsJson && <pre className="approval-inline__args">{argsJson}</pre>}
        </div>
      )}
      {pending && onApprove && (
        <>
          <div className="approval-inline__actions">
            <button type="button" className="chip chip--primary" onClick={() => onApprove(authorization, "allowed_once")}>{t("act.approval.allowOnce")}</button>
            <button type="button" className="chip" title={t("act.approval.projectHint")} onClick={() => onApprove(authorization, "allowed_project")}>{t("act.approval.allowProject")}</button>
            <button type="button" className="chip" onClick={() => onApprove(authorization, "denied")}>{t("act.approval.deny")}</button>
            {onNotify && (
              <button type="button" className="chip" disabled={notifying} onClick={() => onNotify(authorization)}>
                {t("act.approval.notifyIm")}
              </button>
            )}
          </div>
        </>
      )}
    </div>
  );
}

function StatusGlyph({ status }: { status: ActivityRow["status"] }) {
  if (status === "run") return <span className="act-spinner" role="img" aria-label={t("act.status.running")} />;
  if (status === "pending") return <Icon name="clock" size={12} />;
  if (status === "err") return <Icon name="alert" size={12} />;
  return null;
}

/** 工具行进行中计时：每秒刷新，让长耗时步骤有"还活着"的实时反馈。 */
function RunningTimer({ since }: { since?: string }) {
  const parsed = since ? Date.parse(since) : NaN;
  const startRef = useRef<number>(Number.isFinite(parsed) ? parsed : Date.now());
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    setNow(Date.now());
    const id = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(id);
  }, []);
  const seconds = Math.max(0, Math.floor((now - startRef.current) / 1000));
  return <span className="act-row__timer">{tf("act.row.runningFor", { seconds })}</span>;
}

function RowDetail({
  row,
  onOpenBrowser,
}: {
  row: ActivityRow;
  onOpenBrowser?: (url: string) => void;
}) {
  const tool = row.tool || "";
  const status = row.status === "err" ? "err" : row.status === "run" || row.status === "pending" ? "run" : "ok";
  if (row.kind === "tool" && row.detailKind === "code") {
    return <CodeToolCard name={tool} args={row.args} result={row.result} status={status} />;
  }
  if (row.kind === "tool" && row.detailKind === "browser") {
    return <BrowserToolCard name={tool} args={row.args} result={row.result} status={status} onOpenInWorkbench={onOpenBrowser} />;
  }
  if (row.kind === "tool" && row.detailKind === "computer") {
    return <ComputerToolCard name={tool} args={row.args} result={row.result} status={status} />;
  }
  if (row.kind === "tool" && row.detailKind === "media") {
    return <MediaToolCard name={tool} args={row.args} result={row.result} status={status} />;
  }
  if (row.kind === "tool" && row.detailKind === "document") {
    return <DocumentToolCard name={tool} args={row.args} result={row.result} status={status} />;
  }
  const args = row.args && Object.keys(row.args).length > 0 ? JSON.stringify(row.args, null, 2) : "";
  const result = row.result || "";
  return (
    <div className="act-detail">
      {args && (
        <div className="act-detail__block">
          <span className="act-detail__label">{t("act.detail.args")}</span>
          <pre>{args}</pre>
        </div>
      )}
      {result && (
        <div className="act-detail__block">
          <span className="act-detail__label">{row.kind === "thought" ? t("act.row.thought") : t("act.detail.result")}</span>
          <pre>{result}</pre>
        </div>
      )}
    </div>
  );
}

function ActivityRowView({
  row,
  authorization,
  onApprove,
  onNotify,
  selected,
  onToggleSelect,
  onOpenBrowser,
}: {
  row: ActivityRow;
  authorization?: TurnAuth;
  onApprove?: (authorization: TurnAuth, decision: Decision) => void;
  onNotify?: (authorization: TurnAuth) => void;
  selected?: boolean;
  onToggleSelect?: (checked: boolean) => void;
  onOpenBrowser?: (url: string) => void;
}) {
  const [open, setOpen] = useState(false);

  if (row.kind === "approval") {
    if (authorization) {
      return (
        <div className={`act-row act-row--approval act-row--${row.status}`}>
          <ApprovalCard
            authorization={authorization}
            actionLabel={row.label}
            onApprove={onApprove}
            onNotify={onNotify}
            selected={selected}
            onToggleSelect={onToggleSelect}
            compact
          />
        </div>
      );
    }
    // No authorization payload (replayed step without detail): render a quiet line.
    return (
      <div className={`act-row act-row--approval act-row--${row.status}`}>
        <div className="act-row__main act-row__main--static">
          <span className="act-row__ic"><Icon name="shield" size={13} /></span>
          <span className="act-row__label">{tf("act.approval.needConfirm", { action: row.label })}</span>
          <span className="act-row__status"><StatusGlyph status={row.status} /></span>
        </div>
      </div>
    );
  }

  const isTool = row.kind === "tool";
  const hasSpecial = isTool && row.detailKind && row.detailKind !== "generic";
  const hasArgs = Boolean(row.args && Object.keys(row.args).length > 0);
  const hasResult = Boolean(row.result);
  const expandable = Boolean(hasSpecial || hasArgs || hasResult);
  const inner = (
    <>
      <span className="act-row__ic" aria-hidden="true"><Icon name={row.icon} size={13} /></span>
      <span className="act-row__label" title={row.label}>{row.label}</span>
      {row.meta && <span className="act-row__meta" title={row.meta}>{row.meta}</span>}
      {row.status === "run" && <RunningTimer since={row.at} />}
      <span className={`act-row__status act-row__status--${row.status}`}>
        <StatusGlyph status={row.status} />
      </span>
      {expandable && (
        <span className="act-row__chev" aria-hidden="true"><Icon name={open ? "chevronDown" : "chevronRight"} size={12} /></span>
      )}
    </>
  );

  return (
    <div className={`act-row act-row--${row.status}${open ? " is-open" : ""}`}>
      {expandable ? (
        <button
          type="button"
          className="act-row__main"
          aria-expanded={open}
          aria-label={tf("act.row.expandAria", { label: `${row.label}${row.meta || ""}` })}
          onClick={() => setOpen((v) => !v)}
        >
          {inner}
        </button>
      ) : (
        <div className="act-row__main act-row__main--static">{inner}</div>
      )}
      {open && expandable && <RowDetail row={row} onOpenBrowser={onOpenBrowser} />}
    </div>
  );
}

function GroupView({
  group,
  turn,
  onApprove,
  onNotify,
  selectedIds,
  onToggleSelect,
  onOpenBrowser,
}: {
  group: ActivityGroup;
  turn: Turn;
  onApprove?: (authorization: TurnAuth, decision: Decision) => void;
  onNotify?: (authorization: TurnAuth) => void;
  selectedIds?: Set<string>;
  onToggleSelect?: (requestId: string, checked: boolean) => void;
  onOpenBrowser?: (url: string) => void;
}) {
  const [open, setOpen] = useState(true);
  const approvals = turn.authorizations?.length ? turn.authorizations : turn.authorization ? [turn.authorization] : [];
  const statusLabel = group.status === "run" ? t("act.status.running")
    : group.status === "pending" ? t("act.approval.pending")
      : group.status === "err" ? t("act.status.error")
        : t("act.status.done");
  const approvalOnly = group.rows.length > 0 && group.rows.every((row) => row.kind === "approval");
  // Trae 式简洁：审批组直接展示卡片；≤2 步的简单动作不再套一层组头。
  const flat = approvalOnly || group.rows.length <= 2;
  return (
    <section className={`act-group act-group--${group.status}${flat ? " act-group--flat" : ""}`} aria-label={group.title}>
      {!flat && (
        <button
          type="button"
          className="act-group__head"
          aria-expanded={open}
          onClick={() => setOpen((v) => !v)}
        >
          <span className="act-group__ic" aria-hidden="true"><Icon name={group.icon} size={13} /></span>
          <span className="act-group__title">{group.title}</span>
          {group.status === "run" && <span className="act-spinner" aria-hidden="true" />}
          {group.status === "err" && <Icon name="alert" size={12} className="act-group__err" />}
          <span className="act-group__progress">{group.done}/{group.total}</span>
          <span className="visually-hidden">{statusLabel}</span>
          <span className="act-group__chev" aria-hidden="true"><Icon name={open ? "chevronDown" : "chevronRight"} size={12} /></span>
        </button>
      )}
      {(flat || open) && (
        <div className="act-rows">
          {group.rows.map((row) => {
            const authorization = row.kind === "approval"
              ? approvals.find((a) => (row.requestId && a.request_id === row.requestId) || a.tool === row.tool)
              : undefined;
            return (
              <ActivityRowView
                key={row.id}
                row={{ ...row, status: authorization ? (authorization.status === "approved" ? "ok" : authorization.status === "pending" ? "pending" : "err") : row.status }}
                authorization={authorization}
                onApprove={onApprove}
                onNotify={onNotify}
                selected={Boolean(authorization?.request_id && selectedIds?.has(authorization.request_id))}
                onToggleSelect={authorization?.request_id && onToggleSelect ? (checked) => onToggleSelect(authorization.request_id!, checked) : undefined}
                onOpenBrowser={onOpenBrowser}
              />
            );
          })}
        </div>
      )}
    </section>
  );
}

export default function ActivityStream({
  turn,
  streaming,
  onApprove,
  onBatchDecision,
  onNotify,
  onOpenBrowser,
}: {
  turn: Turn;
  streaming: boolean;
  onApprove?: (authorization: TurnAuth, decision: Decision) => void;
  onBatchDecision?: (ids: string[], decision: "allowed_once" | "denied") => void;
  onNotify?: (authorization: TurnAuth) => void;
  onOpenBrowser?: (url: string) => void;
}) {
  useLocale();
  const { groups } = buildActivity(turn, streaming);
  const approvals = turn.authorizations?.length ? turn.authorizations : turn.authorization ? [turn.authorization] : [];
  const pendingAuths = approvals.filter((a) => a.status === "pending" && a.request_id);
  const pendingIds = pendingAuths.map((a) => a.request_id as string);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  useEffect(() => {
    setSelected((prev) => {
      const kept = [...prev].filter((id) => pendingIds.includes(id));
      return kept.length === prev.size ? prev : new Set(kept);
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pendingIds.join("|")]);
  if (groups.length === 0) return null;
  const allSelected = pendingIds.length > 0 && pendingIds.every((id) => selected.has(id));
  const toggleAll = (checked: boolean) => {
    setSelected(checked ? new Set(pendingIds) : new Set());
  };
  const toggleOne = (id: string, checked: boolean) => {
    setSelected((prev) => {
      const next = new Set(prev);
      if (checked) next.add(id); else next.delete(id);
      return next;
    });
  };
  const chosenIds = pendingIds.filter((id) => selected.has(id));
  return (
    <div className="activity">
      {pendingIds.length >= 2 && onBatchDecision && (
        <div className="approval-batch" role="group" aria-label={t("act.approval.batchAria")}>
          <label className="approval-batch__all">
            <input type="checkbox" checked={allSelected} onChange={(e) => toggleAll(e.target.checked)} />
            {t("act.approval.selectAll")}
          </label>
          <span className="approval-batch__count">{tf("act.approval.selectedCount", { count: String(chosenIds.length) })}</span>
          <button
            type="button"
            className="chip chip--primary"
            disabled={chosenIds.length === 0}
            onClick={() => onBatchDecision(chosenIds, "allowed_once")}
          >
            {tf("act.approval.batchAllow", { count: String(chosenIds.length) })}
          </button>
          <button
            type="button"
            className="chip"
            disabled={chosenIds.length === 0}
            onClick={() => onBatchDecision(chosenIds, "denied")}
          >
            {tf("act.approval.batchDeny", { count: String(chosenIds.length) })}
          </button>
        </div>
      )}
      {groups.map((group) => (
        <GroupView
          key={group.id}
          group={group}
          turn={turn}
          onApprove={onApprove}
          onNotify={onNotify}
          selectedIds={selected}
          onToggleSelect={toggleOne}
          onOpenBrowser={onOpenBrowser}
        />
      ))}
    </div>
  );
}
