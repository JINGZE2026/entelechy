import { useCallback, useEffect, useState } from "react";
import { logIgnored } from "../lib/log";

export type Theme = "dark" | "light";

export function readStoredTheme(): Theme {
  try {
    const saved = window.localStorage.getItem("entelechy_theme_v2");
    return saved === "dark" ? "dark" : "light";
  } catch (err) {
    logIgnored("read_stored_theme", err);
    return "light";
  }
}

/** Theme preference: validated localStorage read, DOM attribute sync, toggle helper. */
export function useTheme() {
  const [theme, setTheme] = useState<Theme>(readStoredTheme);

  useEffect(() => {
    document.documentElement.setAttribute("data-theme", theme);
    try {
      localStorage.setItem("entelechy_theme_v2", theme);
    } catch (err) {
      logIgnored("persist_theme", err);
    }
  }, [theme]);

  const toggleTheme = useCallback(() => {
    setTheme((t) => (t === "dark" ? "light" : "dark"));
  }, []);

  return { theme, setTheme, toggleTheme };
}
