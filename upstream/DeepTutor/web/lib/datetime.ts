import type { AppLanguage } from "@/i18n/languages";

export type Language = AppLanguage;

/**
 * The locale for dates, times and numbers: the interface language (the
 * `<html lang>` the app sets), so the Chinese interface no longer shows
 * "1 minute ago". Falls back to en-US on the server and for a missing or
 * invalid tag.
 */
export function interfaceLocale(): string {
  const lang = typeof document === "undefined" ? "" : document.documentElement?.lang || "";
  if (!lang) return "en-US";
  try {
    return Intl.getCanonicalLocales(lang)[0] ?? "en-US";
  } catch {
    return "en-US";
  }
}

export function getLocale(_lang: Language): string {
  return interfaceLocale();
}

export function formatDate(
  date: Date,
  lang: Language,
  options: Intl.DateTimeFormatOptions = {
    year: "numeric",
    month: "short",
    day: "numeric",
  },
): string {
  return new Intl.DateTimeFormat(getLocale(lang), options).format(date);
}

export function formatTime(
  date: Date,
  lang: Language,
  options: Intl.DateTimeFormatOptions = { hour: "2-digit", minute: "2-digit" },
): string {
  return new Intl.DateTimeFormat(getLocale(lang), options).format(date);
}
