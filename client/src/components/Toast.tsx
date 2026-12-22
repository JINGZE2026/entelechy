import React, { createContext, useCallback, useContext, useState } from "react";
import { Icon } from "../lib/icons";

type ToastKind = "ok" | "err" | "info";
interface ToastItem {
  id: number;
  kind: ToastKind;
  msg: string;
  out?: boolean;
}

const Ctx = createContext<(msg: string, kind?: ToastKind) => void>(() => {});

export function ToastProvider({ children }: { children: React.ReactNode }) {
  const [items, setItems] = useState<ToastItem[]>([]);

  const push = useCallback((msg: string, kind: ToastKind = "info") => {
    const id = Date.now() + Math.random();
    setItems((p) => [...p, { id, kind, msg }]);
    setTimeout(() => {
      setItems((p) => p.map((t) => (t.id === id ? { ...t, out: true } : t)));
      setTimeout(() => setItems((p) => p.filter((t) => t.id !== id)), 250);
    }, 2600);
  }, []);

  return (
    <Ctx.Provider value={push as any}>
      {children}
      <div className="toasts" role="status" aria-live="polite">
        {items.map((t) => (
          <div key={t.id} className={`toast ${t.kind} ${t.out ? "out" : ""}`}>
            <span className="toast__ic">
              <Icon name={t.kind === "ok" ? "check" : t.kind === "err" ? "alert" : "sparkles"} size={14} />
            </span>
            {t.msg}
          </div>
        ))}
      </div>
    </Ctx.Provider>
  );
}

export function useToast() {
  return useContext(Ctx);
}
