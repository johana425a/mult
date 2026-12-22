import type { ResponseLanguage } from "@/context/app-shell-storage";

export type ResponseLanguageOption = {
  value: ResponseLanguage;
  label: string;
};

/**
 * The languages an answer can be written in, each in its own name.
 *
 * Kept apart from the settings store: the message box offers the same list, and
 * a conversation must not load the whole settings page for it (ADR 0023).
 */
export const RESPONSE_LANGUAGE_OPTIONS: readonly ResponseLanguageOption[] = [
  { value: "en", label: "English" },
  { value: "zh", label: "简体中文" },
  { value: "zh-tw", label: "繁體中文" },
  { value: "ja", label: "日本語" },
  { value: "ko", label: "한국어" },
  { value: "es", label: "Español" },
  { value: "fr", label: "Français" },
  { value: "de", label: "Deutsch" },
  { value: "ru", label: "Русский" },
  { value: "pt", label: "Português" },
  { value: "it", label: "Italiano" },
  { value: "ar", label: "العربية" },
  { value: "pl", label: "Polski" },
  { value: "uk", label: "Українська" },
  { value: "ms", label: "Bahasa Melayu" },
];
