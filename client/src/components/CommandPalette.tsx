import { useEffect, useMemo, useRef, useState } from "react";
import { Icon } from "../lib/icons";
import { useFocusTrap } from "../lib/focus";
import { t as tr } from "../i18n/strings";

export interface Cmd {
  id: string;
  name: string;
  desc?: string;
  icon: string;
  key?: string;
  run: () => void;
}

interface Props {
  open: boolean;
  onClose: () => void;
  commands: Cmd[];
}

export default function CommandPalette({ open, onClose, commands }: Props) {
  const [q, setQ] = useState("");
  const [sel, setSel] = useState(0);
  const inputRef = useRef<HTMLInputElement>(null);
  const panelRef = useRef<HTMLDivElement>(null);
  useFocusTrap(panelRef, open);

  const list = useMemo(() => {
    const t = q.trim().toLowerCase();
    if (!t) return commands;
    return commands.filter((c) => (c.name + " " + (c.desc || "")).toLowerCase().includes(t));
  }, [q, commands]);

  useEffect(() => {
    if (open) {
      setQ("");
      setSel(0);
      setTimeout(() => inputRef.current?.focus(), 10);
    }
  }, [open]);

  useEffect(() => setSel(0), [q]);

  if (!open) return null;

  const onKey = (e: React.KeyboardEvent) => {
    if (e.key === "ArrowDown") {
      e.preventDefault();
      setSel((s) => Math.min(s + 1, list.length - 1));
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      setSel((s) => Math.max(s - 1, 0));
    } else if (e.key === "Enter") {
      e.preventDefault();
      list[sel]?.run();
    } else if (e.key === "Escape") {
      onClose();
    }
  };

  return (
    <div className="overlay" onMouseDown={onClose}>
      <div
        className="palette"
        ref={panelRef}
        role="dialog"
        aria-modal="true"
        aria-label={tr("palette.title")}
        onMouseDown={(e) => e.stopPropagation()}
        onKeyDown={onKey}
      >
        <div className="palette__search">
          <Icon name="search" size={18} />
          <input
            ref={inputRef}
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder={tr("palette.placeholder")}
            aria-label={tr("palette.inputAria")}
          />
        </div>
        <div className="palette__list" role="listbox" aria-label={tr("palette.listAria")}>
          {list.length === 0 && <div className="palette__empty">{tr("palette.empty")}</div>}
          {list.map((c, i) => (
            <button
              type="button"
              key={c.id}
              tabIndex={-1}
              role="option"
              aria-selected={i === sel}
              className={`palette__item ${i === sel ? "sel" : ""}`}
              onMouseEnter={() => setSel(i)}
              onClick={() => c.run()}
            >
              <span className="pi-ic"><Icon name={c.icon} size={15} /></span>
              <span className="pi-text">
                <span className="pi-name">{c.name}</span>
                {c.desc && <span className="pi-desc">{c.desc}</span>}
              </span>
              {c.key && <span className="pi-key kbd">{c.key}</span>}
            </button>
          ))}
        </div>
        <div className="palette__foot">
          <span><span className="kbd">↑↓</span> {tr("palette.foot.select")}</span>
          <span><span className="kbd">Enter</span> {tr("palette.foot.run")}</span>
          <span><span className="kbd">Esc</span> {tr("palette.foot.close")}</span>
        </div>
      </div>
    </div>
  );
}
