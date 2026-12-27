import { useCallback, useEffect, useState } from "react";
import { Icon } from "../lib/icons";
import { projectLabel } from "../lib/projectLabel";
import { t, tf } from "../i18n/strings";
import type { StringKey } from "../i18n/strings";
import * as api from "../api";
import ConfirmDialog from "./ConfirmDialog";
import type { ExplicitMemoryItem } from "../api";

interface Props {
  onToast?: (ok: boolean, text: string) => void;
}

type KindFilter = "all" | "preference" | "correction" | "project_context";

const KIND_LABELS: Record<string, StringKey> = {
  preference: "evo.explicit.kind.preference",
  correction: "evo.explicit.kind.correction",
  project_context: "evo.explicit.kind.project_context",
};

function fmtTime(value: number | null | undefined): string {
  if (!value) return "—";
  const d = new Date(value * 1000);
  if (Number.isNaN(d.getTime())) return "—";
  return d.toLocaleString(undefined, { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" });
}

function isExpired(item: ExplicitMemoryItem): boolean {
  return Boolean(item.expires_at && item.expires_at * 1000 < Date.now());
}

export default function ExplicitMemoryPane({ onToast }: Props) {
  const [items, setItems] = useState<ExplicitMemoryItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [projectFilter, setProjectFilter] = useState("");
  const [kindFilter, setKindFilter] = useState<KindFilter>("all");
  const [includeDeleted, setIncludeDeleted] = useState(false);

  const [retentionDays, setRetentionDays] = useState<number>(90);
  const [cleanupDays, setCleanupDays] = useState<string>("");
  const [cleanupBusy, setCleanupBusy] = useState(false);

  const [accessProject, setAccessProject] = useState("");
  const [accessAllowed, setAccessAllowed] = useState<boolean | null>(null);
  const [accessBusy, setAccessBusy] = useState(false);

  const [editing, setEditing] = useState<{ id: string | null; kind: string; content: string; project: string } | null>(null);
  const [confirm, setConfirm] = useState<{ title: string; description: string; confirmLabel: string; onConfirm: () => void } | null>(null);

  const notify = (ok: boolean, text: string) => onToast?.(ok, text);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await api.listExplicitMemories({
        project: projectFilter.trim() || undefined,
        kind: kindFilter === "all" ? undefined : kindFilter,
        includeDeleted,
      });
      setItems(res.memories || []);
    } catch (e: any) {
      setError(e?.message || t("evo.error"));
      setItems([]);
    } finally {
      setLoading(false);
    }
  }, [projectFilter, kindFilter, includeDeleted]);

  const loadPolicy = useCallback(async () => {
    try {
      const policy = await api.getMemoryRetentionPolicy();
      setRetentionDays(policy.explicit_retention_days || 90);
    } catch {
      /* keep default */
    }
  }, []);

  const loadAccess = useCallback(async (project: string) => {
    const key = project.trim();
    if (!key) {
      setAccessAllowed(null);
      return;
    }
    try {
      const state = await api.getMemoryProjectAccess(key);
      setAccessAllowed(Boolean(state.allowed));
    } catch {
      setAccessAllowed(null);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);
  useEffect(() => { void loadPolicy(); }, [loadPolicy]);
  useEffect(() => { void loadAccess(accessProject); }, [accessProject, loadAccess]);

  const openNew = () => setEditing({ id: null, kind: "preference", content: "", project: projectFilter.trim() || "*" });
  const openEdit = (item: ExplicitMemoryItem) =>
    setEditing({ id: item.id, kind: item.kind, content: item.content, project: item.project });

  const saveEdit = async () => {
    if (!editing) return;
    const content = editing.content.trim();
    if (!content) {
      notify(false, t("evo.explicit.contentRequired"));
      return;
    }
    try {
      if (editing.id) {
        await api.updateExplicitMemory(editing.id, { kind: editing.kind, content, project: editing.project.trim() || "*" });
      } else {
        await api.createExplicitMemory({ kind: editing.kind, content, project: editing.project.trim() || "*" });
      }
      setEditing(null);
      notify(true, t("evo.explicit.saved"));
      await load();
    } catch (e: any) {
      notify(false, e?.message || t("evo.explicit.saveFailed"));
    }
  };

  const askDelete = (item: ExplicitMemoryItem, hard: boolean) => setConfirm({
    title: hard ? t("evo.explicit.hardDeleteTitle") : t("evo.explicit.deleteTitle"),
    description: hard ? t("evo.explicit.hardDeleteDesc") : t("evo.explicit.deleteDesc"),
    confirmLabel: hard ? t("evo.explicit.hardDelete") : t("evo.explicit.delete"),
    onConfirm: () => {
      setConfirm(null);
      void (async () => {
        try {
          await api.deleteExplicitMemory(item.id, hard);
          notify(true, hard ? t("evo.explicit.purged") : t("evo.explicit.deleted"));
          await load();
        } catch (e: any) {
          notify(false, e?.message || t("evo.error"));
        }
      })();
    },
  });

  const askCleanup = () => {
    const raw = cleanupDays.trim();
    const days = raw ? Number(raw) : retentionDays;
    if (!Number.isFinite(days) || days < 1) {
      notify(false, t("evo.explicit.cleanupInvalid"));
      return;
    }
    const rounded = Math.round(days);
    setConfirm({
      title: t("evo.explicit.cleanupTitle"),
      description: tf("evo.explicit.cleanupDesc", { days: String(rounded) }),
      confirmLabel: t("evo.explicit.cleanupConfirm"),
      onConfirm: () => {
        setConfirm(null);
        setCleanupBusy(true);
        void (async () => {
          try {
            const result = await api.cleanupMemoryRetention(rounded);
            notify(true, tf("evo.explicit.cleanupDone", { count: String(result.purged ?? 0) }));
            await load();
          } catch (e: any) {
            notify(false, e?.message || t("evo.error"));
          } finally {
            setCleanupBusy(false);
          }
        })();
      },
    });
  };

  const toggleAccess = async () => {
    const key = accessProject.trim();
    if (!key || accessAllowed === null) return;
    setAccessBusy(true);
    try {
      const next = !accessAllowed;
      await api.setMemoryProjectAccess(key, next);
      setAccessAllowed(next);
      notify(true, t("evo.explicit.accessUpdated"));
    } catch (e: any) {
      notify(false, e?.message || t("evo.error"));
    } finally {
      setAccessBusy(false);
    }
  };

  return (
    <div className="explicit-pane">
      <div className="explicit-pane__toolbar">
        <input
          className="explicit-pane__input"
          value={projectFilter}
          onChange={(e) => setProjectFilter(e.target.value)}
          placeholder={t("evo.explicit.projectFilterPlaceholder")}
          aria-label={t("evo.explicit.projectFilterPlaceholder")}
        />
        <select value={kindFilter} onChange={(e) => setKindFilter(e.target.value as KindFilter)} aria-label={t("evo.explicit.kindFilter")}>
          <option value="all">{t("evo.explicit.kind.all")}</option>
          <option value="preference">{t("evo.explicit.kind.preference")}</option>
          <option value="correction">{t("evo.explicit.kind.correction")}</option>
          <option value="project_context">{t("evo.explicit.kind.project_context")}</option>
        </select>
        <label className="explicit-pane__check">
          <input type="checkbox" checked={includeDeleted} onChange={(e) => setIncludeDeleted(e.target.checked)} />
          {t("evo.explicit.includeDeleted")}
        </label>
        <button type="button" className="btn primary" onClick={openNew}>{t("evo.explicit.add")}</button>
        <button type="button" className="btn" onClick={() => void load()} disabled={loading}>{t("evo.explicit.refresh")}</button>
      </div>

      <div className="explicit-pane__policy">
        <span>{tf("evo.explicit.retentionPolicy", { days: String(retentionDays) })}</span>
        <input
          type="number"
          min={1}
          value={cleanupDays}
          onChange={(e) => setCleanupDays(e.target.value)}
          placeholder={String(retentionDays)}
          aria-label={t("evo.explicit.cleanupDays")}
        />
        <button type="button" className="btn" onClick={askCleanup} disabled={cleanupBusy}>{t("evo.explicit.cleanup")}</button>
      </div>

      <div className="explicit-pane__access">
        <strong>{t("evo.explicit.accessTitle")}</strong>
        <input
          className="explicit-pane__input"
          value={accessProject}
          onChange={(e) => setAccessProject(e.target.value)}
          placeholder={t("evo.explicit.accessProject")}
          aria-label={t("evo.explicit.accessProject")}
        />
        <button
          type="button"
          className={`btn ${accessAllowed ? "primary" : ""}`}
          onClick={() => void toggleAccess()}
          disabled={!accessProject.trim() || accessAllowed === null || accessBusy}
          aria-pressed={accessAllowed === true}
        >
          {accessAllowed ? t("evo.explicit.accessAllowedOn") : t("evo.explicit.accessAllowedOff")}
        </button>
        <span className="explicit-pane__hint">{t("evo.explicit.accessHint")}</span>
      </div>

      {error && <div className="explicit-pane__error" role="alert">{error}</div>}
      <div className="explicit-pane__count">{tf("evo.explicit.count", { count: String(items.length) })}</div>

      <div className="explicit-pane__list">
        {items.map((item) => {
          const expired = isExpired(item);
          const deleted = item.status === "deleted";
          return (
            <article className={`explicit-card ${deleted ? "is-deleted" : ""}`} key={item.id}>
              <div className="explicit-card__head">
                <span className="evo-badge">{t(KIND_LABELS[item.kind] || "evo.explicit.kind.preference")}</span>
                {deleted && <span className="evo-badge err">{t("evo.explicit.deletedBadge")}</span>}
                {expired && !deleted && <span className="evo-badge err">{t("evo.explicit.expired")}</span>}
                <span className="evo-card__title">{projectLabel(item.project)}</span>
                <span className="evo-card__tag">{tf("evo.explicit.version", { version: String(item.version) })}</span>
                <span className="evo-card__date">{fmtTime(item.updated_at)}</span>
                <span className="evo-card__ops">
                  {!deleted && (
                    <button type="button" className="evo-op" title={t("evo.explicit.edit")} aria-label={t("evo.explicit.edit")} onClick={() => openEdit(item)}>
                      <Icon name="penLine" size={13} />
                    </button>
                  )}
                  <button type="button" className="evo-op" title={t("evo.explicit.delete")} aria-label={t("evo.explicit.delete")} onClick={() => askDelete(item, false)}>
                    {t("evo.explicit.delete")}
                  </button>
                  <button type="button" className="evo-op is-danger" title={t("evo.explicit.hardDelete")} aria-label={t("evo.explicit.hardDelete")} onClick={() => askDelete(item, true)}>
                    {t("evo.explicit.hardDelete")}
                  </button>
                </span>
              </div>
              <div className="explicit-card__content">{item.content}</div>
              <div className="evo-card__meta">
                <span className="chip">{tf("evo.explicit.source", { source: item.source || "user" })}</span>
                {item.expires_at && <span className={`chip ${expired ? "err" : ""}`}>{tf("evo.explicit.expiresAt", { time: fmtTime(item.expires_at) })}</span>}
              </div>
            </article>
          );
        })}
        {!items.length && !loading && (
          <div className="auto-empty">
            <Icon name="db" size={28} />
            <p>{t("evo.explicit.empty")}</p>
            <p className="muted">{t("evo.explicit.emptyHint")}</p>
            <button type="button" className="btn" onClick={openNew}>{t("evo.explicit.addFirst")}</button>
          </div>
        )}
      </div>

      {editing && (
        <div className="evo-edit-backdrop" onClick={(e) => { e.stopPropagation(); setEditing(null); }}>
          <div className="evo-edit" role="dialog" aria-modal="true" aria-labelledby="explicit-edit-title" onClick={(e) => e.stopPropagation()}>
            <div className="evo-edit__head">
              <strong id="explicit-edit-title">{editing.id ? t("evo.explicit.editTitle") : t("evo.explicit.newTitle")}</strong>
              <button type="button" className="iconbtn" onClick={() => setEditing(null)} aria-label={t("evo.explicit.cancel")}><Icon name="x" size={14} /></button>
            </div>
            <div className="evo-edit__body">
              <label className="evo-edit__field">
                <span>{t("evo.explicit.kind")}</span>
                <select value={editing.kind} onChange={(e) => setEditing((cur) => cur ? { ...cur, kind: e.target.value } : cur)}>
                  <option value="preference">{t("evo.explicit.kind.preference")}</option>
                  <option value="correction">{t("evo.explicit.kind.correction")}</option>
                  <option value="project_context">{t("evo.explicit.kind.project_context")}</option>
                </select>
              </label>
              <label className="evo-edit__field">
                <span>{t("evo.explicit.content")}</span>
                <textarea rows={4} value={editing.content} onChange={(e) => setEditing((cur) => cur ? { ...cur, content: e.target.value } : cur)} />
              </label>
              <label className="evo-edit__field">
                <span>{t("evo.explicit.project")}</span>
                <input value={editing.project} onChange={(e) => setEditing((cur) => cur ? { ...cur, project: e.target.value } : cur)} />
              </label>
            </div>
            <div className="evo-edit__foot">
              <button type="button" className="btn" onClick={() => setEditing(null)}>{t("evo.explicit.cancel")}</button>
              <button type="button" className="btn primary" onClick={() => void saveEdit()}>{t("evo.explicit.confirm")}</button>
            </div>
          </div>
        </div>
      )}

      <div onClick={(e) => e.stopPropagation()}>
        <ConfirmDialog
          open={Boolean(confirm)}
          title={confirm?.title || t("evo.explicit.hardDeleteTitle")}
          description={confirm?.description || ""}
          confirmLabel={confirm?.confirmLabel || t("evo.explicit.confirm")}
          cancelLabel={t("evo.explicit.cancel")}
          tone="danger"
          onConfirm={() => { const action = confirm?.onConfirm; setConfirm(null); action?.(); }}
          onCancel={() => setConfirm(null)}
        />
      </div>
    </div>
  );
}
