'use client';

import { createContext, useContext, useEffect, ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { type Locale, defaultLocale, supportedLocales } from '@/lib/i18n';
import '@/lib/i18n/config';

const LOCALE_STORAGE_KEY = 'locale';
/** The interface language DeepSteam had when it last opened this app. */
const APP_LOCALE_STORAGE_KEY = 'deepsteam-locale';

/** Match a browser language code (e.g. 'en', 'zh-TW') to a supported locale */
function resolveLocale(lang: string): Locale {
  // Exact match
  const exact = supportedLocales.find((l) => l.code === lang);
  if (exact) return exact.code;
  // Prefix match: 'en' → 'en-US', 'zh' → 'zh-CN'
  const prefix = lang.split('-')[0].toLowerCase();
  const match = supportedLocales.find((l) => l.code.toLowerCase().startsWith(prefix));
  return match?.code ?? defaultLocale;
}

export function resolveInitialLocale(stored: string | null, browserLanguage?: string): Locale {
  const editionDefault = process.env.NEXT_PUBLIC_DEEPSTEAM_DEFAULT_LANGUAGE === 'zh'
    ? defaultLocale : browserLanguage;
  return resolveLocale(stored || editionDefault || defaultLocale);
}

/**
 * DeepSteam names its interface language (`?lang=`) when it opens a page here.
 * A language picked in this app's own menu keeps winning until the learner
 * changes DeepSteam's language: the latest choice counts.
 */
export function localeForVisit(
  visit: { picked: string | null; app: string | null; lastApp: string | null },
  browserLanguage?: string,
): { locale: Locale; keepPicked: boolean } {
  const keepPicked = !(visit.app && visit.lastApp && visit.app !== visit.lastApp);
  const known = (keepPicked && visit.picked) || visit.app || visit.lastApp;
  return { locale: resolveInitialLocale(known, browserLanguage), keepPicked };
}

type I18nContextType = {
  locale: Locale;
  setLocale: (locale: Locale) => void;
  t: (key: string, options?: Record<string, unknown>) => string;
};

const I18nContext = createContext<I18nContextType | undefined>(undefined);

export function I18nProvider({ children }: { children: ReactNode }) {
  const { t, i18n } = useTranslation();

  const locale = (i18n.language || defaultLocale) as Locale;

  // Detect language after hydration to avoid SSR mismatch.
  // i18next handles fallback automatically: if the detected language
  // has no matching JSON file, it falls back to fallbackLng.
  useEffect(() => {
    try {
      const app = new URLSearchParams(window.location.search).get('lang');
      const { locale: target, keepPicked } = localeForVisit(
        {
          picked: localStorage.getItem(LOCALE_STORAGE_KEY),
          app,
          lastApp: localStorage.getItem(APP_LOCALE_STORAGE_KEY),
        },
        navigator.language,
      );
      if (target !== i18n.language) i18n.changeLanguage(target);
      if (app) localStorage.setItem(APP_LOCALE_STORAGE_KEY, app);
      if (!keepPicked) localStorage.removeItem(LOCALE_STORAGE_KEY);
    } catch {
      // localStorage unavailable, keep default
    }
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  // Fonts choose the Chinese or the Japanese form of a character by this.
  useEffect(() => {
    document.documentElement.lang = locale;
  }, [locale]);

  const setLocale = (newLocale: Locale) => {
    i18n.changeLanguage(newLocale);
    try {
      localStorage.setItem(LOCALE_STORAGE_KEY, newLocale);
    } catch {
      // localStorage unavailable
    }
  };

  return <I18nContext.Provider value={{ locale, setLocale, t }}>{children}</I18nContext.Provider>;
}

export function useI18n() {
  const context = useContext(I18nContext);
  if (!context) {
    throw new Error('useI18n must be used within I18nProvider');
  }
  return context;
}
