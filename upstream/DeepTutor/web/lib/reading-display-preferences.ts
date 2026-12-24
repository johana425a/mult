import { browserStorage } from "@/shared/storage";

export type ReaderTheme = "auto" | "sepia" | "night";
export type EpubSpreadMode = "none" | "auto";

export interface ReaderDisplayPreferences {
  fontSize: number;
  lineWidth: number;
  serif: boolean;
  readerTheme: ReaderTheme;
  spreadMode: EpubSpreadMode;
}

/**
 * A paper brings all of its colours, under the names of those of the app: a heading, a
 * table or a link on it would otherwise take the ink of the app, as pale as the paper.
 */
const PAPERS: Record<Exclude<ReaderTheme, "auto">, Record<`--${string}`, string>> = {
  sepia: {
    "--background": "#f4ecd8",
    "--foreground": "#473c2c",
    "--card": "#faf5e8",
    "--muted": "#e8dec7",
    "--muted-foreground": "#66583f",
    "--border": "#d6c9ac",
    "--primary": "#8a4318",
    "--destructive": "#9c2f24",
    "--reader-mark-blend": "multiply",
    "--reader-mark-strength": "1",
  },
  night: {
    "--background": "#16181d",
    "--foreground": "#e8e5df",
    "--card": "#1d2027",
    "--muted": "#282c34",
    "--muted-foreground": "#aeaaa2",
    "--border": "#3a3f49",
    "--primary": "#e6a273",
    "--destructive": "#f08a80",
    "--reader-mark-blend": "screen",
    "--reader-mark-strength": "0.55",
  },
};

/** What a reading surface wears, or null where it follows the theme of the app. */
export function readerPaper(theme: ReaderTheme) {
  if (theme === "auto") return null;
  const colours = PAPERS[theme];
  return {
    ...colours,
    background: colours["--background"],
    color: colours["--foreground"],
    accent: colours["--primary"],
  };
}

export const DEFAULT_FONT_SIZE = 17;
export const MIN_FONT_SIZE = 12;
export const MAX_FONT_SIZE = 28;
export const DEFAULT_LINE_WIDTH = 84;
export const MIN_LINE_WIDTH = 48;
export const MAX_LINE_WIDTH = 104;
export const READER_PREFS_KEY = "dt.reader.textPreferences";
export const DEFAULT_READER_DISPLAY_PREFERENCES: ReaderDisplayPreferences = {
  fontSize: DEFAULT_FONT_SIZE,
  lineWidth: DEFAULT_LINE_WIDTH,
  serif: true,
  readerTheme: "auto",
  spreadMode: "none",
};

function bounded(
  value: unknown,
  fallback: number,
  minimum: number,
  maximum: number,
): number {
  return typeof value === "number" && Number.isFinite(value)
    ? Math.min(maximum, Math.max(minimum, value))
    : fallback;
}

export function normaliseReaderDisplayPreferences(
  value: unknown,
): ReaderDisplayPreferences {
  const row =
    value && typeof value === "object"
      ? (value as Record<string, unknown>)
      : {};
  const readerTheme = ["auto", "sepia", "night"].includes(
    String(row.readerTheme),
  )
    ? (row.readerTheme as ReaderTheme)
    : DEFAULT_READER_DISPLAY_PREFERENCES.readerTheme;
  const spreadMode = row.spreadMode === "auto" ? "auto" : "none";
  return {
    fontSize: bounded(
      row.fontSize,
      DEFAULT_FONT_SIZE,
      MIN_FONT_SIZE,
      MAX_FONT_SIZE,
    ),
    lineWidth: bounded(
      row.lineWidth,
      DEFAULT_LINE_WIDTH,
      MIN_LINE_WIDTH,
      MAX_LINE_WIDTH,
    ),
    serif:
      typeof row.serif === "boolean"
        ? row.serif
        : DEFAULT_READER_DISPLAY_PREFERENCES.serif,
    readerTheme,
    spreadMode,
  };
}

export function loadReaderDisplayPreferences(): ReaderDisplayPreferences {
  try {
    return normaliseReaderDisplayPreferences(
      JSON.parse(browserStorage.readRaw("local", READER_PREFS_KEY) || "{}"),
    );
  } catch {
    return DEFAULT_READER_DISPLAY_PREFERENCES;
  }
}

export function saveReaderDisplayPreferences(
  preferences: ReaderDisplayPreferences,
): void {
  browserStorage.writeRaw("local", READER_PREFS_KEY, JSON.stringify(preferences));
}

export type ReaderDisplayShortcut = "increase" | "decrease" | "reset";

export function readerDisplayShortcut(input: {
  key: string;
  modifier: boolean;
  readerHovered: boolean;
  readerFocused: boolean;
}): ReaderDisplayShortcut | null {
  if (!input.modifier || (!input.readerHovered && !input.readerFocused))
    return null;
  if (input.key === "+" || input.key === "=") return "increase";
  if (input.key === "-") return "decrease";
  if (input.key === "0") return "reset";
  return null;
}
