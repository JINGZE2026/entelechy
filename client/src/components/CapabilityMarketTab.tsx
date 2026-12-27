import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Icon } from "../lib/icons";
import { t, tf, useLocale } from "../i18n/strings";
import * as api from "../api";
import type { CapabilitiesMarket, MarketRemoteSkill } from "../api";
import { errorMessage, toneFor, type Notify } from "./capabilityShared";

interface Props {
  notify: Notify;
  onMutated?: () => void;
  /** Incremented by the header "add plugin" button to focus the market search. */
  focusSignal?: number;
}

const SKILLHUB_URL = "https://skillhub.cn";
const CATALOG_LIMIT = 300;
const FEATURED_SIZE = 6;
const MAX_VISIBLE_CATS = 7;

function monogram(title: string): string {
  const trimmed = title.trim();
  return trimmed ? trimmed.slice(0, 1).toUpperCase() : "?";
}

function compactCount(value: number): string {
  if (value >= 1_000_000) return `${(value / 1_000_000).toFixed(1).replace(/\.0$/, "")}M`;
  if (value >= 1000) return `${(value / 1000).toFixed(1).replace(/\.0$/, "")}k`;
  return String(value);
}

function MarketSkeleton() {
  return (
    <div className="capability-market__grid capability-market__grid--skeleton" aria-hidden="true">
      {[0, 1, 2, 3, 4, 5].map((index) => (
        <div className="capability-market__skel" key={index}>
          <div className="capability-skel capability-skel--tile" />
          <div className="capability-skel capability-skel--title" />
          <div className="capability-skel capability-skel--line" />
          <div className="capability-skel capability-skel--line capability-skel--short" />
        </div>
      ))}
    </div>
  );
}

export default function CapabilityMarketTab({ notify, onMutated, focusSignal = 0 }: Props) {
  const locale = useLocale();
  const [data, setData] = useState<CapabilitiesMarket | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [appliedQuery, setAppliedQuery] = useState("");
  const [category, setCategory] = useState("");
  const [catsExpanded, setCatsExpanded] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const searchRef = useRef<HTMLInputElement>(null);

  const load = useCallback(async (search: string) => {
    setLoading(true);
    setError(null);
    try {
      const next = await api.getCapabilitiesMarket(search, CATALOG_LIMIT);
      setData(next);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load(appliedQuery);
  }, [appliedQuery, load]);

  useEffect(() => {
    const timer = window.setTimeout(() => setAppliedQuery(query.trim()), 420);
    return () => window.clearTimeout(timer);
  }, [query]);

  useEffect(() => {
    if (!focusSignal) return;
    const timer = window.setTimeout(() => searchRef.current?.focus(), 60);
    return () => window.clearTimeout(timer);
  }, [focusSignal]);

  const remoteAll = useMemo(() => data?.remote || [], [data]);
  const categories = useMemo(() => data?.categories || [], [data]);

  const categoryOrder = useMemo(() => {
    const order = new Map<string, number>();
    categories.forEach((cat, index) => order.set(cat.key, index));
    return order;
  }, [categories]);

  const categoryLabels = useMemo(() => {
    const labels = new Map<string, string>();
    for (const cat of categories) labels.set(cat.key, locale === "en-US" ? cat.label_en || cat.label : cat.label);
    return labels;
  }, [categories, locale]);

  const categoryStats = useMemo(() => {
    const counts = new Map<string, number>();
    for (const item of remoteAll) {
      const key = (item.category || "").trim();
      if (!key) continue;
      counts.set(key, (counts.get(key) || 0) + 1);
    }
    const entries = Array.from(counts.entries()).map(([key, count]) => ({
      key,
      count,
      label: categoryLabels.get(key) || key,
    }));
    entries.sort((a, b) => {
      const oa = categoryOrder.get(a.key) ?? 999;
      const ob = categoryOrder.get(b.key) ?? 999;
      return oa - ob || b.count - a.count || a.key.localeCompare(b.key);
    });
    return entries;
  }, [remoteAll, categoryLabels, categoryOrder]);

  const remoteVisible = useMemo(
    () => (category ? remoteAll.filter((item) => item.category === category) : remoteAll),
    [remoteAll, category]
  );

  const featured = useMemo(
    () => (appliedQuery || category ? [] : remoteVisible.slice(0, FEATURED_SIZE)),
    [appliedQuery, category, remoteVisible]
  );

  const gridItems = useMemo(
    () => (appliedQuery || category ? remoteVisible : remoteVisible.slice(FEATURED_SIZE)),
    [appliedQuery, category, remoteVisible]
  );

  const gridTitle = appliedQuery
    ? t("cap.market.sectionResults")
    : category
      ? categoryLabels.get(category) || category
      : t("cap.market.sectionPopular");

  const installedRemoteCount = useMemo(
    () => remoteAll.filter((item) => item.installed).length,
    [remoteAll]
  );

  const visibleCats = useMemo(() => {
    if (catsExpanded) return categoryStats;
    const head = categoryStats.slice(0, MAX_VISIBLE_CATS);
    if (category && !head.some((entry) => entry.key === category)) {
      const active = categoryStats.find((entry) => entry.key === category);
      if (active) return [...head, active];
    }
    return head;
  }, [catsExpanded, categoryStats, category]);

  const install = useCallback(
    async (skill: MarketRemoteSkill) => {
      setBusy(`install:${skill.slug}`);
      try {
        const res = await api.installSkill(skill.slug, {
          namespace: skill.namespace || "",
          version: skill.version || "",
          name: skill.name,
        });
        if (res.success) {
          notify({ ok: true, text: tf("cap.market.installedToast", { name: skill.name }) });
          onMutated?.();
          await load(appliedQuery);
        } else {
          notify({ ok: false, text: tf("cap.market.installFail", { error: res.message || "" }) });
        }
      } catch (err) {
        notify({ ok: false, text: tf("cap.market.installFail", { error: errorMessage(err) }) });
      } finally {
        setBusy(null);
      }
    },
    [notify, onMutated, load, appliedQuery]
  );

  const renderTile = (seed: string, title: string, iconUrl?: string) => (
    <span className={`capability-market__tile capability-market__tile--t${toneFor(seed)}`} aria-hidden="true">
      <span className="capability-market__tile-mono">{monogram(title)}</span>
      {iconUrl ? (
        <img
          className="capability-market__tile-img"
          src={iconUrl}
          alt=""
          loading="lazy"
          onError={(event) => {
            event.currentTarget.style.display = "none";
          }}
        />
      ) : null}
    </span>
  );

  const renderAuthor = (skill: MarketRemoteSkill) => (
    <span className="capability-market__author">
      <span className="capability-market__avatar" aria-hidden="true">
        {monogram(skill.author || "S")}
      </span>
      <span className="capability-market__author-name">{skill.author || "SkillHub"}</span>
      {skill.verified && (
        <span className="capability-market__verified" title={t("cap.market.verified")}>
          <Icon name="check" size={10} />
        </span>
      )}
    </span>
  );

  const renderInstallAction = (skill: MarketRemoteSkill) => {
    const working = busy === `install:${skill.slug}`;
    if (skill.installed) {
      return (
        <span className="capability-market__installed">
          <Icon name="check" size={12} />
          {t("cap.market.installed")}
        </span>
      );
    }
    return (
      <button
        type="button"
        className="capability-market__install"
        onClick={() => void install(skill)}
        disabled={working}
        aria-label={`${t("cap.market.install")} ${skill.name}`}
      >
        {working ? t("cap.market.installing") : t("cap.market.install")}
      </button>
    );
  };

  const renderExternal = (skill: MarketRemoteSkill) =>
    skill.url ? (
      <a
        className="capability-market__iconlink"
        href={skill.url}
        target="_blank"
        rel="noreferrer"
        title={t("cap.market.external")}
        aria-label={`${t("cap.market.external")} ${skill.name}`}
      >
        <Icon name="externalLink" size={13} />
      </a>
    ) : null;

  const skillKey = (skill: MarketRemoteSkill) =>
    skill.canonical || `${skill.namespace || "community"}/${skill.slug}`;

  const renderFeaturedCard = (skill: MarketRemoteSkill) => (
    <article className="capability-market__feat" key={`feat-${skillKey(skill)}`}>
      <header className="capability-market__feat-head">
        {renderTile(skill.slug || skill.name, skill.name, skill.icon_url)}
        <div className="capability-market__feat-title">
          <strong title={skill.name}>{skill.name}</strong>
          {renderAuthor(skill)}
        </div>
        {renderInstallAction(skill)}
      </header>
      <p className="capability-market__feat-desc">{skill.description || t("cap.detail.noDesc")}</p>
      <footer className="capability-market__feat-foot">
        {skill.version ? <span>v{skill.version}</span> : <span>{skill.category_label || skill.category || "SkillHub"}</span>}
        <span className="capability-market__stat">
          <Icon name="download" size={12} />
          {compactCount(skill.downloads)}
        </span>
        {skill.url && (
          <a
            className="capability-market__more"
            href={skill.url}
            target="_blank"
            rel="noreferrer"
            aria-label={`${t("cap.market.external")} ${skill.name}`}
          >
            {t("cap.market.more")}
            <Icon name="chevronRight" size={12} />
          </a>
        )}
      </footer>
    </article>
  );

  const renderRemoteCard = (skill: MarketRemoteSkill) => (
    <article className="capability-market__card" key={skillKey(skill)}>
      <header className="capability-market__card-head">
        {renderTile(skill.slug || skill.name, skill.name, skill.icon_url)}
        <div className="capability-market__card-title">
          <strong title={skill.name}>{skill.name}</strong>
          {renderAuthor(skill)}
        </div>
        <div className="capability-market__card-actions">{renderInstallAction(skill)}</div>
      </header>
      <div className="capability-market__meta">
        {skill.version && <span className="capability-market__ver">v{skill.version}</span>}
        <span className="capability-market__stat">
          <Icon name="download" size={12} />
          {compactCount(skill.downloads)}
        </span>
        <span className="capability-market__stat">
          <span className="capability-market__star" aria-hidden="true">★</span>
          {compactCount(skill.stars)}
        </span>
        <span className="capability-market__meta-end">{renderExternal(skill)}</span>
      </div>
      <p className="capability-market__card-desc">{skill.description || t("cap.detail.noDesc")}</p>
      {(skill.category_label || skill.tags.length > 0) && (
        <div className="capability-market__tags">
          {skill.category_label && (
            <span className="capability-market__tag capability-market__tag--cat">{skill.category_label}</span>
          )}
          {skill.tags.slice(0, 3).map((tag) => (
            <span key={tag}>{tag}</span>
          ))}
        </div>
      )}
    </article>
  );

  const showCats = categoryStats.length > 0;
  const hiddenCatCount = Math.max(0, categoryStats.length - visibleCats.length);

  return (
    <section className="capability-market" aria-label={t("cap.tab.market")}>
      <header className="capability-market__mast">
        <div className="capability-market__mast-main">
          <strong>
            <Icon name="puzzle" size={16} />
            {t("cap.market.heading")}
          </strong>
          <span>{t("cap.market.lead")}</span>
        </div>
        <div className="capability-market__mast-side">
          <span className="capability-market__scale">{t("cap.market.scale")}</span>
          <a className="capability-market__mast-link" href={SKILLHUB_URL} target="_blank" rel="noreferrer">
            {t("cap.market.sourceLink")}
            <Icon name="externalLink" size={12} />
          </a>
        </div>
      </header>

      {error && (
        <div className="capability-inv__error" role="alert">
          <Icon name="alert" size={14} />
          {t("cap.market.error")} · {error}
          <button type="button" className="capability-field__reset" onClick={() => void load(appliedQuery)}>
            {t("cap.market.retry")}
          </button>
        </div>
      )}

      <div className="capability-market__pane">
        <div className="capability-market__search">
          <Icon name="search" size={16} />
          <input
            ref={searchRef}
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder={t("cap.market.searchPh")}
            aria-label={t("cap.market.searchAria")}
          />
          {loading && <Icon name="refresh" size={14} className="spin" />}
          {query && (
            <button
              type="button"
              className="capability-market__clear"
              onClick={() => setQuery("")}
              title={t("cap.market.clearSearch")}
              aria-label={t("cap.market.clearSearch")}
            >
              <Icon name="x" size={13} />
            </button>
          )}
        </div>

        {showCats && (
          <div className="capability-market__cats">
            <button
              type="button"
              className={category === "" ? "active" : ""}
              aria-pressed={category === ""}
              onClick={() => setCategory("")}
            >
              {t("cap.market.all")} ({remoteAll.length})
            </button>
            {visibleCats.map((entry) => (
              <button
                type="button"
                key={entry.key}
                className={category === entry.key ? "active" : ""}
                aria-pressed={category === entry.key}
                onClick={() => setCategory(entry.key)}
              >
                {entry.label} ({entry.count})
              </button>
            ))}
            {categoryStats.length > MAX_VISIBLE_CATS && (
              <button
                type="button"
                className="capability-market__cats-toggle"
                aria-expanded={catsExpanded}
                onClick={() => setCatsExpanded((value) => !value)}
              >
                {catsExpanded ? t("cap.market.collapseCats") : `${t("cap.market.expandCats")}${hiddenCatCount > 0 ? ` (${hiddenCatCount})` : ""}`}
                <Icon name={catsExpanded ? "chevronUp" : "chevronDown"} size={12} />
              </button>
            )}
          </div>
        )}

        {data && installedRemoteCount > 0 && (
          <p className="capability-market__notice" role="status">
            <Icon name="info" size={13} />
            {tf("cap.market.installedHint", { count: installedRemoteCount })}
          </p>
        )}

        {loading && !data && <MarketSkeleton />}

        {data && featured.length > 0 && (
          <section className="capability-market__section">
            <header className="capability-market__section-head">
              <h4>{t("cap.market.sectionRecent")}</h4>
              <span>{tf("cap.market.resultsCount", { total: remoteVisible.length })}</span>
            </header>
            <div className="capability-market__carousel">{featured.map(renderFeaturedCard)}</div>
          </section>
        )}

        {data && (gridItems.length > 0 || featured.length === 0) && (
          <section className="capability-market__section">
            <header className="capability-market__section-head">
              <h4>{gridTitle}</h4>
              <span>{tf("cap.market.resultsCount", { total: remoteVisible.length })}</span>
            </header>
            {!loading && remoteVisible.length === 0 && (
              <div className="capability-empty capability-empty--compact">
                <Icon name="search" size={24} />
                <strong>{t("cap.market.remoteEmpty")}</strong>
              </div>
            )}
            {gridItems.length > 0 && (
              <div className={`capability-market__grid${loading ? " is-loading" : ""}`}>
                {gridItems.map(renderRemoteCard)}
              </div>
            )}
          </section>
        )}
      </div>
    </section>
  );
}
