import { useEffect, useMemo, useRef, useState } from "react";
import { Icon } from "../lib/icons";
import type { SessionItem } from "../types";
import { fmtTime } from "../lib/util";
import { t as tr, tf, useLocale } from "../i18n/strings";
import type { ViewId } from "./Rail";

interface Props {
  version: string;
  sessions: SessionItem[];
  activeId: string | null;
  projects: string[];
  activeProject: string;
  onSelect: (id: string) => void;
  onNew: (project?: string) => void;
  onSelectProject: (p: string, folder?: string) => void;
  onNewProject: (name: string, folder: string) => void;
  onDelete: (id: string) => void;
  view: ViewId;
  onView: (view: ViewId) => void;
  onToggleSidebar: () => void;
  onSettings: () => void;
  theme: "dark" | "light";
  onToggleTheme: () => void;
}

export default function Sidebar({
  version,
  sessions,
  activeId,
  projects,
  activeProject,
  onSelect,
  onNew,
  onSelectProject,
  onNewProject,
  onDelete,
  view,
  onView,
  onToggleSidebar,
  onSettings,
  theme,
  onToggleTheme,
}: Props) {
  useLocale();
  const [q, setQ] = useState("");
  const [moreOpen, setMoreOpen] = useState(false);
  const [collapsed, setCollapsed] = useState<Set<string>>(new Set());
  const [projOpen, setProjOpen] = useState(false);
  const [newProjOpen, setNewProjOpen] = useState(false);
  const projRef = useRef<HTMLDivElement>(null);
  const [newName, setNewName] = useState("");
  const [newFolder, setNewFolder] = useState("");

  // Close project dropdown on outside click.
  useEffect(() => {
    if (!projOpen) return;
    const onDoc = (e: MouseEvent) => {
      if (projRef.current && !projRef.current.contains(e.target as Node)) setProjOpen(false);
    };
    document.addEventListener("mousedown", onDoc);
    return () => document.removeEventListener("mousedown", onDoc);
  }, [projOpen]);

  const filtered = useMemo(() => {
    const kw = q.trim().toLowerCase();
    if (!kw) return sessions;
    return sessions.filter((s) => (s.title || "").toLowerCase().includes(kw));
  }, [sessions, q]);

  const byProject = useMemo(() => {
    const m = new Map<string, SessionItem[]>();
    for (const s of filtered) {
      const p = s.project || "default";
      const arr = m.get(p) || [];
      arr.push(s);
      m.set(p, arr);
    }
    return m;
  }, [filtered]);

  const toggle = (p: string) =>
    setCollapsed((prev) => {
      const n = new Set(prev);
      if (n.has(p)) n.delete(p);
      else n.add(p);
      return n;
    });

  const submitNewProject = () => {
    const name = newName.trim();
    if (!name) return;
    onNewProject(name, newFolder.trim());
    setNewName("");
    setNewFolder("");
    setNewProjOpen(false);
  };

  const ordered = projects.length > 0 ? projects : [...byProject.keys()];

  return (
    <aside className="sidebar">
      <div className="sidebar__top">
        <div className="sidebar__brandline">
          {/* 纸面工坊 v0.9.37：左上角使用完整品牌字标（透明底）。
              旧的行内小标 /logo-mark-transparent.png 保留在 public 作为欢迎区与兜底资产。 */}
          <span className="sidebar__brand-tile sidebar__brand-lockup">
            <img src="/logo-lockup-mark.png" alt="Entelechy" className="sidebar__brand-mark sidebar__brand-mark--light" />
            <img src="/logo-lockup-mark-dark.png" alt="" aria-hidden="true" className="sidebar__brand-mark sidebar__brand-mark--dark" />
          </span>
          <div className="sidebar__brand-actions">
            <button
              type="button"
              className="sidebar__brand-btn"
              onClick={onToggleTheme}
              title={theme === "dark" ? tr("sidebar.theme.toLight") : tr("sidebar.theme.toDark")}
              aria-label={tr("sidebar.theme.toggle")}
            >
              <Icon name={theme === "dark" ? "sun" : "moon"} size={15} />
            </button>
            <button
              type="button"
              className="sidebar__brand-btn"
              onClick={onSettings}
              title={tr("sidebar.settings")}
              aria-label={tr("sidebar.settings")}
            >
              <Icon name="settings" size={15} />
            </button>
          </div>
        </div>
        <div className="sidebar__nav" aria-label={tr("sidebar.nav.aria")}>
          <button type="button" className={`sidebar__nav-btn sidebar__nav-btn--primary${view === "chat" ? " is-active" : ""}`} onClick={() => { onNew(activeProject); onView("chat"); }} title={tr("sidebar.newTask")}>
            <Icon name="newTask" size={16} />
            <span>{tr("sidebar.newTask")}</span>
            <kbd>⌘N</kbd>
          </button>
          {/* 纸面工坊 IA 收敛：一级导航只保留 自动化 / 能力；任务中心已合并进下方
              任务列表；文件浏览、代码工作台、消息网关收进折叠的「更多」，并仍可
              通过 ⌘K、右侧工作台与设置直达。 */}
          <button
            type="button"
            className={`sidebar__nav-btn${view === "automations" ? " is-active" : ""}`}
            onClick={() => onView("automations")}
            title={tr("sidebar.nav.automations")}
            aria-label={tr("sidebar.nav.automations")}
          >
            <Icon name="automation" size={15} />
            <span>{tr("sidebar.nav2.automations")}</span>
          </button>
          <button
            type="button"
            className={`sidebar__nav-btn${view === "skills" ? " is-active" : ""}`}
            onClick={() => onView("skills")}
            title={tr("sidebar.nav.skills")}
            aria-label={tr("sidebar.nav.skills")}
          >
            <Icon name="capability" size={15} />
            <span>{tr("sidebar.nav2.capabilities")}</span>
          </button>
          <button
            type="button"
            className={`sidebar__nav-more${moreOpen ? " is-open" : ""}`}
            onClick={() => setMoreOpen((o) => !o)}
            aria-expanded={moreOpen}
            aria-label={tr("sidebar.more.toggle")}
          >
            <Icon name={moreOpen ? "chevronDown" : "chevronRight"} size={13} />
            <span>{tr("sidebar.more.toggle")}</span>
          </button>
          {moreOpen && (
            <div className="sidebar__more" role="group" aria-label={tr("sidebar.more.toggle")}>
              <button
                type="button"
                className={`sidebar__nav-btn${view === "files" ? " is-active" : ""}`}
                onClick={() => onView("files")}
                title={tr("sidebar.nav.files")}
              >
                <Icon name="folder" size={15} />
                <span>{tr("sidebar.nav.files")}</span>
              </button>
              <button
                type="button"
                className={`sidebar__nav-btn${view === "code" ? " is-active" : ""}`}
                onClick={() => onView("code")}
                title={tr("sidebar.nav.code")}
              >
                <Icon name="code" size={15} />
                <span>{tr("sidebar.nav.code")}</span>
              </button>
              <button
                type="button"
                className={`sidebar__nav-btn${view === "gateway" ? " is-active" : ""}`}
                onClick={() => onView("gateway")}
                title={tr("sidebar.nav.gateway")}
              >
                <Icon name="gateway" size={15} />
                <span>{tr("sidebar.nav.gateway")}</span>
              </button>
            </div>
          )}
        </div>
        <div className="search">
          <Icon name="search" />
          <input
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder={tr("sidebar.search.placeholder")}
            spellCheck={false}
          />
        </div>
        <div className="sidebar__topline">
          <div className="sidebar__section-label">{tr("sidebar.section.projects")}</div>
          <span className="sidebar__scope">{tr("sidebar.scope.local")}</span>
        </div>
        {/* Project selector dropdown (Codex "Codex v" style) — also where new
            projects are created. No separate "新建项目" button elsewhere. */}
        <div className="proj-select" ref={projRef}>
          <button type="button"
            className={`proj-select__btn${projOpen ? " open" : ""}`}
            onClick={() => setProjOpen((o) => !o)}
            title={tr("sidebar.project.switch")}
          >
            <span className="proj-select__ic"><Icon name="folderOpen" size={16} /></span>
            <span className="proj-select__name">{activeProject}</span>
            <span className="proj-select__caret"><Icon name="chevronDown" size={12} /></span>
          </button>
          {projOpen && (
            <div className="proj-select__menu">
              <div className="menu__label">{tr("sidebar.section.projects")}</div>
              {ordered.length === 0 && (
                <div className="menu__hint">{tr("sidebar.project.empty")}</div>
              )}
              {ordered.map((p) => (
                <div
                  key={p}
                  className={`menu__item${p === activeProject ? " active" : ""}`}
                  onClick={() => {
                    onSelectProject(p);
                    setProjOpen(false);
                  }}
                >
                  <Icon name="folderOpen" size={14} />
                  <span>{p}</span>
                  {p === activeProject && <span className="mi-check"><Icon name="check" size={13} /></span>}
                </div>
              ))}
              <div className="menu__sep" />
              <div
                className="menu__item proj-select__new"
                onClick={() => {
                  setProjOpen(false);
                  setNewProjOpen(true);
                }}
              >
                <Icon name="plus" size={13} />
                <span>{tr("sidebar.project.new")}</span>
              </div>
            </div>
          )}
        </div>

        <div className="sidebar__history-label">
          <span>{tr("sidebar.history.recent")}</span>
          <span>{sessions.length || ""}</span>
        </div>
      </div>

      <div className="session-scroll">
        {ordered.length === 0 && (
          <div className="side-empty">
            <Icon name="folder" size={22} />
            <div className="side-empty__t">{q ? tr("sidebar.empty.noMatch") : tr("sidebar.empty.noProjects")}</div>
            <div className="side-empty__s">{q ? tr("sidebar.empty.noMatchHint") : tr("sidebar.empty.noProjectsHint")}</div>
          </div>
        )}

        {ordered.map((p) => {
          const items = byProject.get(p) || [];
          const isCollapsed = collapsed.has(p);
          const isActive = p === activeProject;
          return (
            <div className="proj" key={p}>
              <div className={`proj__head${isActive ? " active" : ""}`}>
                <button
                  type="button"
                  className={`proj-caret${isCollapsed ? "" : " open"}`}
                  aria-label={isCollapsed ? tf("sidebar.project.expand", { name: p }) : tf("sidebar.project.collapse", { name: p })}
                  aria-expanded={!isCollapsed}
                  onClick={() => toggle(p)}
                >
                  <Icon name="chevronRight" size={11} />
                </button>
                <button type="button" className="proj__select" onClick={() => onSelectProject(p)}>
                  <span className="proj__ic"><Icon name="folderOpen" size={13} /></span>
                  <span className="proj__name">{p}</span>
                  <span className="proj__count">{items.length}</span>
                </button>
              </div>
              {!isCollapsed && (
                <div className="proj__sessions">
                  {items.length === 0 && <div className="proj__empty">{tr("sidebar.sessions.empty")}</div>}
                  {items.map((s) => (
                    <div
                      key={s.id}
                      className={`session ${s.id === activeId ? "active" : ""}`}
                    >
                      <button type="button" className="session__open" onClick={() => onSelect(s.id)}>
                        <span className="session__dot" />
                        <span className="session__main">
                          <span className="session__title">{s.title || tr("sidebar.session.untitled")}</span>
                          <span className="session__meta">
                            {tf("sidebar.session.meta", { count: s.message_count, time: fmtTime(s.updated_at) })}
                          </span>
                        </span>
                      </button>
                      <button type="button"
                        className="session__del"
                        title={tr("sidebar.session.delete")}
                        aria-label={tf("sidebar.session.deleteAria", { title: s.title || "" })}
                        onClick={(e) => {
                          e.stopPropagation();
                          onDelete(s.id);
                        }}
                      >
                        <Icon name="trash" size={13} />
                      </button>
                    </div>
                  ))}
                </div>
              )}
            </div>
          );
        })}
      </div>

      <div className="sidebar__foot">
        <button
          type="button"
          className={`sidebar__secondary${view === "evolution" ? " is-active" : ""}`}
          onClick={() => onView("evolution")}
          title={tr("sidebar.nav.evolution")}
          aria-label={tr("sidebar.nav.evolution")}
        >
          <Icon name="library" size={15} />
          <span>{tr("sidebar.nav2.library")}</span>
        </button>
        <div className="sidebar__foot-status">
          <span className="sidebar__status-mark" aria-hidden="true"><Icon name="check" size={11} /></span>
          <span className="sidebar__foot-status-text">
            {sessions.length > 0 ? tf("sidebar.foot.stats", { projects: ordered.length, sessions: sessions.length }) : tr("sidebar.foot.localOnly")}
          </span>
          <span className="sidebar__version">v{version}</span>
          <button
            type="button"
            className="sidebar__collapse"
            onClick={onToggleSidebar}
            title={tr("app.sidebar.collapse")}
            aria-label={tr("app.sidebar.collapse")}
          >
            <Icon name="panelLeft" size={15} />
          </button>
        </div>
        <button
          type="button"
          className="sidebar__user"
          onClick={onSettings}
          title="账户与设置"
        >
          <span className="sidebar__user-avatar" aria-hidden="true">超</span>
          <span className="sidebar__user-text">
            <b>超哥</b>
            <span>已登录 · 个人空间</span>
          </span>
          <span className="sidebar__user-caret" aria-hidden="true"><Icon name="chevronDown" size={14} /></span>
        </button>
      </div>

      {/* ---- New-project modal (Codex-style: name + source folder) ---- */}
      {newProjOpen && (
        <div className="modal-backdrop" onClick={() => setNewProjOpen(false)}>
          <div className="modal" onClick={(e) => e.stopPropagation()}>
            <div className="modal__head">
              <strong>{tr("sidebar.project.new")}</strong>
              <button type="button" className="iconbtn" onClick={() => setNewProjOpen(false)} title={tr("sidebar.modal.close")}>
                <Icon name="x" size={14} />
              </button>
            </div>
            <div className="modal__body">
              <label className="field">
                <span>{tr("sidebar.modal.projectName")}</span>
                <input
                  autoFocus
                  value={newName}
                  onChange={(e) => setNewName(e.target.value)}
                  placeholder={tr("sidebar.modal.projectNamePlaceholder")}
                  onKeyDown={(e) => e.key === "Enter" && submitNewProject()}
                />
              </label>
              <label className="field">
                <span>{tr("sidebar.modal.sourceFolder")}</span>
                <input
                  value={newFolder}
                  onChange={(e) => setNewFolder(e.target.value)}
                  placeholder={tr("sidebar.modal.sourceFolderPlaceholder")}
                  onKeyDown={(e) => e.key === "Enter" && submitNewProject()}
                />
                <span className="field__hint">{tr("sidebar.modal.sourceFolderHint")}</span>
              </label>
            </div>
            <div className="modal__foot">
              <button type="button" className="btn" onClick={() => setNewProjOpen(false)}>{tr("sidebar.modal.cancel")}</button>
              <button type="button" className="btn primary" disabled={!newName.trim()} onClick={submitNewProject}>
                {tr("sidebar.modal.create")}
              </button>
            </div>
          </div>
        </div>
      )}
    </aside>
  );
}
