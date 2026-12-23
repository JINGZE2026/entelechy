// Persistent capability rail (left-most column) — icon-only, Linear-style.
//
// Replaces the previous "popup soup": every capability used to be an isolated
// floating modal reachable only from the top bar or the command palette. The
// rail makes all capabilities permanently visible and switches the main region
// to a full-height view instead of stacking overlays.
import { Icon } from "../lib/icons";
import { t, useLocale } from "../i18n/strings";
import type { StringKey } from "../i18n/strings";

export type ViewId =
  | "chat"
  | "tasks"
  | "evolution"
  | "automations"
  | "skills"
  | "files"
  | "code"
  | "gateway"
  | "trace";

export type RailItem = {
  id: ViewId;
  icon: string;
  label: string;
  hint?: string;
};

type RailDef = {
  id: ViewId;
  icon: string;
  labelKey: StringKey;
  hintKey: StringKey;
};

/** Capability definitions — localized labels are resolved via getRailItems(). */
const RAIL_DEFS: RailDef[] = [
  { id: "chat", icon: "penLine", labelKey: "rail.chat.label", hintKey: "rail.chat.hint" },
  { id: "tasks", icon: "listChecks", labelKey: "rail.tasks.label", hintKey: "rail.tasks.hint" },
  { id: "automations", icon: "calendarCheck", labelKey: "rail.automations.label", hintKey: "rail.automations.hint" },
  { id: "skills", icon: "sparkles", labelKey: "rail.skills.label", hintKey: "rail.skills.hint" },
  { id: "evolution", icon: "brain", labelKey: "rail.evolution.label", hintKey: "rail.evolution.hint" },
  { id: "code", icon: "code", labelKey: "rail.code.label", hintKey: "rail.code.hint" },
  { id: "files", icon: "folder", labelKey: "rail.files.label", hintKey: "rail.files.hint" },
  { id: "gateway", icon: "radio", labelKey: "rail.gateway.label", hintKey: "rail.gateway.hint" },
  { id: "trace", icon: "trace", labelKey: "rail.trace.label", hintKey: "rail.trace.hint" },
];

/** Resolve rail items in the current locale. Call at render time, not module load. */
export function getRailItems(): RailItem[] {
  return RAIL_DEFS.map((def) => ({
    id: def.id,
    icon: def.icon,
    label: t(def.labelKey),
    hint: t(def.hintKey),
  }));
}

type Props = {
  view: ViewId;
  onView: (v: ViewId) => void;
  sidebarOpen: boolean;
  onToggleSidebar: () => void;
  onSettings: () => void;
  onPalette: () => void;
  theme: "dark" | "light";
  onToggleTheme: () => void;
};

export default function Rail({
  view,
  onView,
  sidebarOpen,
  onToggleSidebar,
  onSettings,
  onPalette,
  theme,
  onToggleTheme,
}: Props) {
  // Subscribe to locale so the rail re-renders on language switch.
  useLocale();
  const items = getRailItems();
  const sidebarToggleLabel = sidebarOpen ? t("rail.collapse") : t("rail.expand");
  return (
    <nav className="rail" aria-label={t("rail.nav.aria")}>
      {/* Brand mark lives at the top of the rail (Linear-style); the top bar
          is reserved for context, not identity. */}
      <button type="button"
        className="rail__logo"
        onClick={() => onView("chat")}
        title={t("rail.logo.title")}
      >
        <img src="/logo.png" alt="Entelechy" className="logo-img" />
      </button>
      <button type="button"
        className={`rail__toggle${sidebarOpen ? " is-open" : ""}`}
        onClick={onToggleSidebar}
        aria-label={sidebarToggleLabel}
        title={sidebarToggleLabel}
      >
        <Icon name="panelLeft" size={16} />
      </button>
      <div className="rail__group rail__group--primary" aria-label={t("rail.group.primary")}>
        {items.map((item) => (
          <button type="button"
            key={item.id}
            className={`rail__btn${view === item.id ? " is-active" : ""}`}
            onClick={() => onView(item.id)}
            aria-label={item.label}
            title={item.hint ? `${item.label} — ${item.hint}` : item.label}
          >
            <Icon name={item.icon} size={18} />
          </button>
        ))}
      </div>

      <div className="rail__spacer" />

      <div className="rail__group rail__group--foot">
        <button type="button" className="rail__btn" onClick={onPalette} aria-label={t("palette.title")} title={t("rail.command.title")}>
          <Icon name="command" size={18} />
        </button>
        <button type="button"
          className="rail__btn"
          onClick={onToggleTheme}
          aria-label={t("rail.theme.toggle")}
          title={theme === "dark" ? t("rail.theme.toLight") : t("rail.theme.toDark")}
        >
          <Icon name={theme === "dark" ? "sun" : "moon"} size={18} />
        </button>
        <button type="button" className="rail__btn" onClick={onSettings} aria-label={t("rail.settings")} title={t("rail.settings")}>
          <Icon name="settings" size={18} />
        </button>
      </div>
    </nav>
  );
}
