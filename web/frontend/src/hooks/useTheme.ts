import { useCallback, useEffect, useState } from "react";

export type Theme = "system" | "light" | "dark";
export const THEME_KEY = "forge-web.theme";
const QUERY = "(prefers-color-scheme: dark)";

export function storedTheme(): Theme {
  try {
    const value = window.localStorage.getItem(THEME_KEY);
    return value === "light" || value === "dark" ? value : "system";
  } catch {
    return "system";
  }
}

/** "system" removes the attribute so the CSS follows the system setting. */
export function applyTheme(theme: Theme): void {
  if (theme === "system") document.documentElement.removeAttribute("data-theme");
  else document.documentElement.setAttribute("data-theme", theme);
}

function systemPrefersDark(): boolean {
  return typeof window.matchMedia === "function" && window.matchMedia(QUERY).matches;
}

/** Theme choice (C11: the browser may remember it). The button reads the theme it switches to. */
export function useTheme() {
  const [theme, setTheme] = useState<Theme>(storedTheme);
  const [systemDark, setSystemDark] = useState(systemPrefersDark);
  useEffect(() => { applyTheme(theme); }, [theme]);
  useEffect(() => {
    if (typeof window.matchMedia !== "function") return;
    const media = window.matchMedia(QUERY);
    if (typeof media.addEventListener !== "function") return;
    const changed = () => setSystemDark(media.matches);
    media.addEventListener("change", changed);
    return () => media.removeEventListener("change", changed);
  }, []);
  const shown: "light" | "dark" = theme === "system" ? (systemDark ? "dark" : "light") : theme;
  const toggle = useCallback(() => {
    const next: Theme = shown === "dark" ? "light" : "dark";
    try { window.localStorage.setItem(THEME_KEY, next); } catch { /* storage unavailable: still switch */ }
    setTheme(next);
  }, [shown]);
  return { theme, shown, toggle, label: shown === "dark" ? "Light theme" : "Dark theme" };
}
