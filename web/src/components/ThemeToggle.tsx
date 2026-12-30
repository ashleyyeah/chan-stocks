"use client";

/**
 * Flat hairline Light/Dark utility toggle for the header bar. Manages the
 * `data-theme` attribute on <html> ("light" | "dark"), persists the choice to
 * localStorage under "chan-theme", and broadcasts a "chan-theme-change"
 * CustomEvent so canvas-based charts can re-theme without a reload. The
 * pre-paint theme is applied by the inline script in layout.tsx; this
 * component syncs its label state from that on mount.
 */

import { useCallback, useEffect, useState } from "react";

type Theme = "light" | "dark";

const STORAGE_KEY = "chan-theme";
export const THEME_CHANGE_EVENT = "chan-theme-change";

/** Read the persisted theme, falling back to the OS preference. */
function readInitialTheme(): Theme {
  if (typeof window === "undefined") return "light";
  try {
    const stored = window.localStorage.getItem(STORAGE_KEY);
    if (stored === "light" || stored === "dark") return stored;
  } catch {
    // Storage unavailable (private mode / disabled cookies): use OS preference.
  }
  return window.matchMedia("(prefers-color-scheme: dark)").matches
    ? "dark"
    : "light";
}

/** Apply `data-theme` to <html> and notify chart listeners. */
function applyTheme(next: Theme) {
  document.documentElement.dataset.theme = next;
  window.dispatchEvent(new CustomEvent(THEME_CHANGE_EVENT, { detail: next }));
}

export default function ThemeToggle() {
  // Server render and first client render both start at "light" so hydration
  // matches; the mount effect corrects the label from localStorage/OS.
  const [theme, setTheme] = useState<Theme>("light");

  useEffect(() => {
    const next = readInitialTheme();
    setTheme(next);
    applyTheme(next);
  }, []);

  const toggle = useCallback(() => {
    const next: Theme = theme === "dark" ? "light" : "dark";
    try {
      window.localStorage.setItem(STORAGE_KEY, next);
    } catch {
      // Persist best-effort; the theme still applies for this session.
    }
    setTheme(next);
    applyTheme(next);
  }, [theme]);

  return (
    <button
      type="button"
      className="topbar-action"
      aria-label="Toggle color theme"
      onClick={toggle}
    >
      {theme === "dark" ? "Light" : "Dark"}
    </button>
  );
}