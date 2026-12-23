// Modified for DeepSteam on 2026-12-22: previews read the theme's own tokens; upstream Apache-2.0 notices retained.
"use client";

import { Check } from "lucide-react";

import type { UiSettings } from "@/features/settings/store/SettingsStore";
import { THEME_CLASSES } from "@/lib/theme";

type Theme = UiSettings["theme"];

/** Puts a theme's tokens on a tile, whatever theme the window itself wears.
 *  No colour is repeated here, so a preview cannot drift from its theme. */
function previewClasses(theme: Theme): string {
  return THEME_CLASSES[theme].join(" ") || "theme-light";
}

// A miniature of the app: the frame with one selected row, and a page with a
// card and a button. The scenic themes add their river (app/scenic-themes.css).
function MiniPreview() {
  return (
    <div className="ds-theme-preview" aria-hidden>
      <div className="ds-theme-preview-rail">
        <i style={{ width: "62%" }} />
        <i data-active style={{ width: "88%" }} />
        <i style={{ width: "54%" }} />
        <i style={{ width: "66%" }} />
        <i style={{ width: "46%" }} />
      </div>
      <div className="ds-theme-preview-page">
        <div className="ds-theme-preview-card">
          <i style={{ width: "44%" }} />
          <i style={{ width: "86%" }} />
          <i style={{ width: "68%" }} />
          <b />
        </div>
      </div>
    </div>
  );
}

export function ThemePreviewCard({
  theme,
  label,
  selected,
  onSelect,
}: {
  theme: Theme;
  label: string;
  selected: boolean;
  onSelect: (theme: Theme) => void;
}) {
  return (
    <button
      type="button"
      onClick={() => onSelect(theme)}
      aria-pressed={selected}
      className={`group relative flex flex-col items-stretch gap-2 rounded-xl border p-1.5 text-left transition-all focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)] ${
        selected
          ? "border-[var(--foreground)] bg-[var(--card)] shadow-sm"
          : "border-[var(--border)]/60 bg-transparent hover:border-[var(--border)] hover:bg-[var(--muted)]/25"
      }`}
    >
      <div
        className="relative overflow-hidden rounded-lg"
        style={{ aspectRatio: "5 / 3" }}
      >
        <div data-theme-preview={theme} className={`ds-theme-tile ${previewClasses(theme)}`}>
          <MiniPreview />
        </div>
        {selected && (
          <div className="absolute right-1.5 top-1.5 flex h-4 w-4 items-center justify-center rounded-full bg-[var(--foreground)] text-[var(--background)]">
            <Check className="h-2.5 w-2.5" strokeWidth={3} />
          </div>
        )}
      </div>
      <div className="flex items-center justify-between gap-2 px-1 pb-0.5">
        <span
          className={`min-w-0 truncate text-[12.5px] tracking-tight ${
            selected
              ? "font-medium text-[var(--foreground)]"
              : "text-[var(--muted-foreground)] group-hover:text-[var(--foreground)]"
          }`}
        >
          {label}
        </span>
        <div className={`flex shrink-0 -space-x-1 ${previewClasses(theme)}`} data-theme-preview={theme}>
          {["--primary", "--ds-accent2", "--ds-glow"].map((token) => (
            <span
              key={token}
              className="h-2.5 w-2.5 rounded-full"
              style={{ background: `var(${token}, var(--foreground))`, boxShadow: "0 0 0 1px rgba(120,120,130,.28)" }}
            />
          ))}
        </div>
      </div>
    </button>
  );
}
