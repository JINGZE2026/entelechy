import { useCallback, useEffect, useState } from "react";
import { Icon } from "../lib/icons";
import { t, tf } from "../i18n/strings";
import * as api from "../api";
import type { CapabilitiesConfig, CapabilityField, CapabilityNamespace, CapabilityValue } from "../api";
import { ComputerActionCard, GatewayActionCard, McpActionCard, SkillMarketCard } from "./CapabilityActions";
import { CapabilityIcon, errorMessage, sameValue, tk, type Notify } from "./capabilityShared";

interface Props {
  notify: Notify;
  onUseSkill: (name: string) => void;
  onOpenGateway?: () => void;
  /** Called after any write so the capability list refetches on next visit. */
  onMutated?: () => void;
}

interface ConfigCardProps {
  ns: CapabilityNamespace;
  draft: Record<string, CapabilityValue>;
  expanded: boolean;
  saving: boolean;
  error: string | null;
  onToggle: () => void;
  onChange: (key: string, value: CapabilityValue) => void;
  onResetField: (field: CapabilityField) => void;
  onRestore: () => void;
  onDiscard: () => void;
  onSave: () => void;
}

function ConfigCard({
  ns,
  draft,
  expanded,
  saving,
  error,
  onToggle,
  onChange,
  onResetField,
  onRestore,
  onDiscard,
  onSave,
}: ConfigCardProps) {
  const readOnly = !ns.writable;
  const dirty = ns.fields.some((field) => !sameValue(field, draft[field.key], ns.values[field.key]));
  const canRestore = ns.fields.some((field) => !sameValue(field, draft[field.key], ns.defaults[field.key]));
  const overriddenCount = ns.fields.filter((field) => ns.overridden[field.key]).length;

  return (
    <article className={`capability-row-card capability-config__card${expanded ? " is-open" : ""}`} data-namespace={ns.id}>
      <button
        type="button"
        className="capability-card__hit"
        onClick={onToggle}
        aria-expanded={expanded}
      >
        <CapabilityIcon
          icon={ns.id === "tools" ? "sliders" : "browser"}
          tone={ns.id === "tools" ? "blue" : "cyan"}
          kind={ns.id === "tools" ? "profile" : "browser"}
          size={26}
        />
        <span className="capability-card__main">
          <span className="capability-card__title">
            <strong>{tk(ns.title_key)}</strong>
            {overriddenCount > 0 && (
              <span className="capability-badge warn">
                {t("cap.cfg.overridden")} · {overriddenCount}
              </span>
            )}
            {dirty && <span className="capability-badge">{t("cap.cfg.unsaved")}</span>}
          </span>
          <span className="capability-card__desc">{tk(ns.desc_key)}</span>
        </span>
        <span className="capability-config__chevron">
          <Icon name={expanded ? "chevronUp" : "chevronDown"} size={16} />
        </span>
      </button>

      {expanded && (
        <div className="capability-config__body">
          {ns.fields.map((field) => {
            const inputId = `cap-field-${ns.id}-${field.key}`;
            const value = draft[field.key];
            const overridden = Boolean(ns.overridden[field.key]);
            const differsFromDefault = !sameValue(field, value, ns.defaults[field.key]);
            return (
              <div className={`capability-field${overridden ? " is-overridden" : ""}`} key={field.key}>
                <div className="capability-field__label">
                  <label htmlFor={inputId}>{tk(field.label_key)}</label>
                  {overridden && <span className="capability-badge warn">{t("cap.cfg.overridden")}</span>}
                </div>
                <div className="capability-field__control">
                  {field.kind === "select" && (
                    <select
                      id={inputId}
                      value={String(value ?? "")}
                      onChange={(event) => onChange(field.key, event.target.value)}
                      disabled={readOnly || saving}
                    >
                      {(field.options || []).map((option) => (
                        <option key={option.value} value={option.value}>
                          {tk(option.label_key)}
                        </option>
                      ))}
                    </select>
                  )}
                  {field.kind === "textarea" && (
                    <textarea
                      id={inputId}
                      rows={3}
                      value={String(value ?? "")}
                      placeholder={field.placeholder}
                      onChange={(event) => onChange(field.key, event.target.value)}
                      disabled={readOnly || saving}
                    />
                  )}
                  {(field.kind === "text" || field.kind === "number") && (
                    <input
                      id={inputId}
                      type={field.kind === "number" ? "number" : "text"}
                      value={String(value ?? "")}
                      placeholder={field.placeholder}
                      min={field.min}
                      max={field.max}
                      step={field.step}
                      onChange={(event) => onChange(field.key, event.target.value)}
                      disabled={readOnly || saving}
                    />
                  )}
                  <div className="capability-field__meta">
                    <p className="capability-field__hint">{tk(field.hint_key)}</p>
                    {differsFromDefault && (
                      <button
                        type="button"
                        className="capability-field__reset"
                        onClick={() => onResetField(field)}
                        disabled={readOnly || saving}
                      >
                        {t("cap.cfg.resetField")}
                      </button>
                    )}
                  </div>
                </div>
              </div>
            );
          })}

          <div className="capability-config__foot">
            {readOnly && (
              <span className="capability-config__readonly">
                <Icon name="lock" size={13} /> {t("cap.cfg.readOnly")}
              </span>
            )}
            {error && (
              <span className="capability-config__error" role="alert">
                <Icon name="alert" size={14} /> {error}
              </span>
            )}
            <div className="capability-config__actions">
              <button type="button" className="btn" onClick={onRestore} disabled={readOnly || saving || !canRestore}>
                {t("cap.cfg.reset")}
              </button>
              <button type="button" className="btn" onClick={onDiscard} disabled={saving || !dirty}>
                {t("cap.cfg.discard")}
              </button>
              <button type="button" className="btn primary" onClick={onSave} disabled={readOnly || saving || !dirty}>
                {saving ? t("cap.cfg.saving") : dirty ? t("cap.cfg.save") : t("cap.cfg.saved")}
              </button>
            </div>
          </div>
        </div>
      )}
    </article>
  );
}

export default function CapabilityConfigTab({ notify, onUseSkill, onOpenGateway, onMutated }: Props) {
  const [cfg, setCfg] = useState<CapabilitiesConfig | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [drafts, setDrafts] = useState<Record<string, Record<string, CapabilityValue>>>({});
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});
  const [savingNs, setSavingNs] = useState<string | null>(null);
  const [saveErrors, setSaveErrors] = useState<Record<string, string>>({});

  const loadConfig = useCallback(async (keepDirty: boolean) => {
    setLoading(true);
    setError(null);
    try {
      const next = await api.getCapabilitiesConfig();
      setCfg(next);
      setExpanded((prev) => {
        const out: Record<string, boolean> = {};
        for (const ns of next.namespaces) out[ns.id] = prev[ns.id] ?? false;
        return out;
      });
      setDrafts((prev) => {
        const out: Record<string, Record<string, CapabilityValue>> = {};
        for (const ns of next.namespaces) {
          const before = prev[ns.id];
          const dirty =
            keepDirty && before
              ? ns.fields.some((field) => !sameValue(field, before[field.key], ns.values[field.key]))
              : false;
          out[ns.id] = dirty && before ? before : { ...ns.values };
        }
        return out;
      });
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadConfig(false);
  }, [loadConfig]);

  const clearSaveError = useCallback((nsId: string) => {
    setSaveErrors((prev) => {
      if (!prev[nsId]) return prev;
      const next = { ...prev };
      delete next[nsId];
      return next;
    });
  }, []);

  const changeField = useCallback((nsId: string, key: string, value: CapabilityValue) => {
    setDrafts((prev) => ({ ...prev, [nsId]: { ...(prev[nsId] || {}), [key]: value } }));
    clearSaveError(nsId);
  }, [clearSaveError]);

  const resetField = useCallback((ns: CapabilityNamespace, field: CapabilityField) => {
    setDrafts((prev) => ({
      ...prev,
      [ns.id]: { ...(prev[ns.id] || {}), [field.key]: ns.defaults[field.key] },
    }));
    clearSaveError(ns.id);
  }, [clearSaveError]);

  const discardDraft = useCallback((ns: CapabilityNamespace) => {
    setDrafts((prev) => ({ ...prev, [ns.id]: { ...ns.values } }));
    clearSaveError(ns.id);
  }, [clearSaveError]);

  const restoreDefaults = useCallback((ns: CapabilityNamespace) => {
    setDrafts((prev) => ({ ...prev, [ns.id]: { ...ns.defaults } }));
    clearSaveError(ns.id);
  }, [clearSaveError]);

  const toggleCard = useCallback((nsId: string) => {
    setExpanded((prev) => ({ ...prev, [nsId]: !prev[nsId] }));
  }, []);

  const saveNamespace = useCallback(async (ns: CapabilityNamespace) => {
    if (!cfg || savingNs) return;
    const draft = drafts[ns.id] || ns.values;
    const patch: Record<string, CapabilityValue> = {};
    for (const field of ns.fields) {
      const value = draft[field.key];
      if (sameValue(field, value, ns.values[field.key])) continue;
      if (field.kind === "number") {
        const raw = String(value ?? "").trim();
        const num = Number(raw);
        const invalid =
          !raw ||
          !Number.isFinite(num) ||
          (field.min !== undefined && num < field.min) ||
          (field.max !== undefined && num > field.max);
        if (invalid) {
          setSaveErrors((prev) => ({ ...prev, [ns.id]: tf("cap.cfg.invalid", { error: tk(field.label_key) }) }));
          return;
        }
        patch[field.key] = num;
      } else {
        const text = String(value ?? "");
        if (text.length > 4000) {
          setSaveErrors((prev) => ({ ...prev, [ns.id]: tf("cap.cfg.invalid", { error: tk(field.label_key) }) }));
          return;
        }
        patch[field.key] = text;
      }
    }
    if (Object.keys(patch).length === 0) return;
    setSavingNs(ns.id);
    clearSaveError(ns.id);
    try {
      const res = await api.saveCapabilitiesConfig({ namespace: ns.id, patch, revision: cfg.revision });
      setCfg(res.config);
      const fresh = res.config.namespaces.find((item) => item.id === ns.id);
      setDrafts((prev) => ({ ...prev, [ns.id]: fresh ? { ...fresh.values } : { ...ns.values } }));
      notify({ ok: true, text: t("cap.cfg.savedToast") });
      onMutated?.();
    } catch (err) {
      const status = err instanceof api.ApiError ? err.status : 0;
      const message =
        status === 409
          ? t("cap.cfg.conflict")
          : status === 400 || status === 422
            ? tf("cap.cfg.invalid", { error: errorMessage(err) })
            : tf("cap.cfg.saveFailed", { error: errorMessage(err) });
      setSaveErrors((prev) => ({ ...prev, [ns.id]: message }));
      // Conflict: refresh stored values in the background but keep the draft so
      // the user can decide to discard and retry.
      if (status === 409) void loadConfig(true);
    } finally {
      setSavingNs(null);
    }
  }, [cfg, drafts, savingNs, clearSaveError, loadConfig, notify, onMutated]);

  return (
    <section className="capability-config" aria-label={t("cap.tab.config")}>
      <div className="capability-sec">
        <h3 className="capability-sec__title">{t("cap.cfg.section")}</h3>
        {loading && !cfg && <div className="capability-hub__loading">{t("cap.cfg.loading")}</div>}
        {error && !cfg && (
          <div className="capability-empty capability-empty--compact" role="alert">
            <Icon name="alert" size={26} />
            <strong>{t("cap.cfg.error")}</strong>
            <p>{error}</p>
            <button type="button" className="btn" onClick={() => void loadConfig(false)}>
              {t("cap.cfg.retry")}
            </button>
          </div>
        )}
        {cfg && cfg.namespaces.length === 0 && (
          <div className="capability-empty capability-empty--compact">
            <Icon name="sliders" size={26} />
            <strong>{t("cap.cfg.empty")}</strong>
          </div>
        )}
        {cfg && cfg.namespaces.length > 0 && (
          <div className="capability-rows">
            {cfg.namespaces.map((ns) => (
              <ConfigCard
                key={ns.id}
                ns={ns}
                draft={drafts[ns.id] || ns.values}
                expanded={expanded[ns.id] ?? false}
                saving={savingNs === ns.id}
                error={saveErrors[ns.id] || null}
                onToggle={() => toggleCard(ns.id)}
                onChange={(key, value) => changeField(ns.id, key, value)}
                onResetField={(field) => resetField(ns, field)}
                onRestore={() => restoreDefaults(ns)}
                onDiscard={() => discardDraft(ns)}
                onSave={() => void saveNamespace(ns)}
              />
            ))}
          </div>
        )}
      </div>

      <div className="capability-sec">
        <h3 className="capability-sec__title">{t("cap.cfg.actionTitle")}</h3>
        <div className="capability-rows">
          <ComputerActionCard notify={notify} onMutated={onMutated} />
          <McpActionCard notify={notify} onMutated={onMutated} />
          <GatewayActionCard notify={notify} onOpenGateway={onOpenGateway} />
          <SkillMarketCard notify={notify} onMutated={onMutated} onUseSkill={onUseSkill} />
        </div>
      </div>
    </section>
  );
}
