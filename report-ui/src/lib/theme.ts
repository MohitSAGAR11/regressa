/** Follows the system's light or dark setting until someone picks one here. */
import { useState } from "react";

export type Theme = "light" | "dark";

const KEY = "regressa-theme";
const isTheme = (value: unknown): value is Theme => value === "light" || value === "dark";

/** Storage can be switched off, or missing for a file opened from disk. The report works without it. */
function stored(): Theme | null {
  try {
    const value = window.localStorage.getItem(KEY);
    return isTheme(value) ? value : null;
  } catch {
    return null;
  }
}

function store(theme: Theme): void {
  try {
    window.localStorage.setItem(KEY, theme);
  } catch {
    // The choice then lasts until the page is closed.
  }
}

const apply = (theme: Theme): void => document.documentElement.setAttribute("data-theme", theme);

export function applyStoredTheme(): void {
  const theme = stored();
  if (theme) apply(theme);
}

const current = (): Theme => {
  const chosen = document.documentElement.getAttribute("data-theme");
  if (isTheme(chosen)) return chosen;
  return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
};

export function useTheme(): readonly [Theme, () => void] {
  const [theme, setTheme] = useState(current);
  const toggle = () => {
    const next = theme === "dark" ? "light" : "dark";
    apply(next);
    store(next);
    setTheme(next);
  };
  return [theme, toggle];
}
