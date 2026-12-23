/**
 * Theme persistence utilities
 * Preserves user choices, with the DeepSteam warm-dark theme for new profiles.
 */

import { browserStorage } from "@/shared/storage";

export type Theme = "light" | "dark" | "glass" | "snow";

export const THEME_STORAGE_KEY = "deeptutor-theme";
export const DEFAULT_THEME: Theme = "dark";

type ThemeChangeListener = (theme: Theme) => void;
const themeListeners = new Set<ThemeChangeListener>();

/**
 * Subscribe to theme changes
 */
export function subscribeToThemeChanges(
  listener: ThemeChangeListener,
): () => void {
  themeListeners.add(listener);
  return () => themeListeners.delete(listener);
}

/**
 * Notify all listeners of theme change
 */
function notifyThemeChange(theme: Theme): void {
  themeListeners.forEach((listener) => listener(theme));
}

/**
 * Get the stored theme from localStorage
 */
export function getStoredTheme(): Theme | null {
  if (typeof window === "undefined") return null;

  try {
    const stored = browserStorage.readRaw("local", THEME_STORAGE_KEY);
    if (
      stored === "light" ||
      stored === "dark" ||
      stored === "glass" ||
      stored === "snow"
    ) {
      return stored;
    }
  } catch (e) {
    // Silently fail - localStorage may be disabled
  }

  return null;
}

/**
 * Save theme to localStorage
 */
export function saveThemeToStorage(theme: Theme): boolean {
  if (typeof window === "undefined") return false;

  try {
    return browserStorage.writeRaw("local", THEME_STORAGE_KEY, theme);
  } catch (e) {
    // Silently fail - localStorage may be disabled or full
    return false;
  }
}

/**
 * Get system preference for theme.
 * Retained for callers that explicitly request the system preference.
 */
export function getSystemTheme(): Theme {
  if (typeof window === "undefined") return "snow";

  return window.matchMedia("(prefers-color-scheme: dark)").matches
    ? "dark"
    : "snow";
}

/** The classes that carry each theme's colours; "light" is the bare :root. */
export const THEME_CLASSES: Record<Theme, readonly string[]> = {
  snow: ["theme-snow"],
  light: [],
  dark: ["dark"],
  glass: ["dark", "theme-glass"],
};

/**
 * Apply theme to document
 */
export function applyThemeToDocument(theme: Theme): void {
  if (typeof document === "undefined") return;

  const html = document.documentElement;

  html.classList.remove("dark", "theme-glass", "theme-snow");
  html.classList.add(...THEME_CLASSES[theme]);
}

/** Cross-fades the window to a new theme; anything else applies at once. */
function changeThemeOnScreen(theme: Theme): void {
  const apply = () => applyThemeToDocument(theme);
  if (
    typeof document === "undefined" ||
    typeof document.startViewTransition !== "function" ||
    document.hidden ||
    themeOnScreen() === theme ||
    window.matchMedia("(prefers-reduced-motion: reduce)").matches
  ) {
    apply();
    return;
  }
  // A second change skips the first cross-fade, which rejects its promises.
  const transition = document.startViewTransition(apply);
  transition.ready.catch(() => {});
  transition.finished.catch(() => {});
}

function themeOnScreen(): Theme {
  const { classList } = document.documentElement;
  if (classList.contains("theme-glass")) return "glass";
  if (classList.contains("theme-snow")) return "snow";
  return classList.contains("dark") ? "dark" : "light";
}

/**
 * Initialize theme on app startup
 * Priority: saved user preference > DeepSteam's warm-dark default.
 */
export function initializeTheme(): Theme {
  // Check localStorage first
  const stored = getStoredTheme();
  if (stored) {
    applyThemeToDocument(stored);
    return stored;
  }

  applyThemeToDocument(DEFAULT_THEME);
  saveThemeToStorage(DEFAULT_THEME);
  return DEFAULT_THEME;
}

/**
 * Set theme and persist it
 */
export function setTheme(theme: Theme): void {
  changeThemeOnScreen(theme);
  saveThemeToStorage(theme);
  notifyThemeChange(theme);
}
