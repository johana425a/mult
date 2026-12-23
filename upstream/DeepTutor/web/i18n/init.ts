// Modified for DeepSteam on 2026-12-22: catalogs load per language on demand
// instead of shipping every language in the root app shell.
import i18n, { type Resource } from "i18next";
import { initReactI18next } from "react-i18next";

import { brandAppCatalog } from "@/lib/product-brand";
import { normalizeLanguage, type AppLanguage } from "./languages";

export { APP_LANGUAGES, isAppLanguage, normalizeLanguage } from "./languages";
export type { AppLanguage } from "./languages";

type Catalog = Record<string, string>;
type LoadedLanguage = "en" | "zh";
export interface LanguageCatalogs {
  app: Catalog;
  deepsteam: Catalog;
}

const FALLBACK_LANGUAGE: LoadedLanguage = "en";

/** The only owner of how a language's catalogs are fetched. Each language is a
 *  separate lazy chunk, so the shared shell never carries every translation. */
const CATALOG_LOADERS: Record<LoadedLanguage, () => Promise<LanguageCatalogs>> = {
  en: async () => {
    const [app, deepsteam] = await Promise.all([
      import("@/locales/en/app.json"),
      import("@/locales/en/standalone.json"),
    ]);
    return { app: app.default as Catalog, deepsteam: deepsteam.default as Catalog };
  },
  zh: async () => {
    const [app, deepsteam] = await Promise.all([
      import("@/locales/zh/app.json"),
      import("@/locales/zh/standalone.json"),
    ]);
    return { app: app.default as Catalog, deepsteam: deepsteam.default as Catalog };
  },
};

const registered = new Map<LoadedLanguage, LanguageCatalogs>();
const pending = new Map<LoadedLanguage, Promise<void>>();

let _initialized = false;

function loadedLanguage(language: unknown): LoadedLanguage {
  return normalizeLanguage(language) === "zh" ? "zh" : "en";
}

function resourceFor(catalogs: LanguageCatalogs) {
  return { app: brandAppCatalog(catalogs.app), deepsteam: catalogs.deepsteam };
}

function addCatalogs(code: LoadedLanguage, catalogs: LanguageCatalogs) {
  const resource = resourceFor(catalogs);
  i18n.addResourceBundle(code, "app", resource.app, true, true);
  i18n.addResourceBundle(code, "deepsteam", resource.deepsteam, true, true);
}

/**
 * Make catalogs available synchronously. Rendered tests use this so that
 * `initI18n` keeps translating on the first render; the app itself loads
 * catalogs on demand with `ensureLanguage`.
 */
export function registerLanguageCatalogs(language: AppLanguage, catalogs: LanguageCatalogs) {
  const code = loadedLanguage(language);
  registered.set(code, catalogs);
  if (_initialized) addCatalogs(code, catalogs);
}

export function initI18n(language?: unknown) {
  if (_initialized) return i18n;

  const resources: Resource = {};
  for (const [code, catalogs] of registered) resources[code] = resourceFor(catalogs);

  i18n.use(initReactI18next).init({
    resources,
    // Languages that are not registered up front arrive through ensureLanguage.
    partialBundledLanguages: true,
    lng: normalizeLanguage(language),
    fallbackLng: FALLBACK_LANGUAGE,
    // Use a single default namespace to keep lookups simple.
    // We intentionally keep keySeparator disabled so keys like "Generating..." remain valid.
    defaultNS: "app",
    ns: ["app", "deepsteam"],
    keySeparator: false,
    // No key names its namespace: "a:b" is a text with a colon, often one of the server's,
    // and must not lose what stands in front of it.
    nsSeparator: false,
    interpolation: {
      escapeValue: false,
    },
    returnEmptyString: false,
    returnNull: false,
    // Components outside the provider (toasts, navigation) re-render when a
    // lazily loaded catalog arrives, not only when the language changes.
    react: { bindI18nStore: "added" },
  });

  _initialized = true;
  return i18n;
}

function hasCatalogs(code: LoadedLanguage) {
  return i18n.hasResourceBundle(code, "app") && i18n.hasResourceBundle(code, "deepsteam");
}

function loadCatalogs(code: LoadedLanguage): Promise<void> {
  if (hasCatalogs(code)) return Promise.resolve();
  const existing = pending.get(code);
  if (existing) return existing;
  const request = (async () => {
    addCatalogs(code, registered.get(code) ?? (await CATALOG_LOADERS[code]()));
  })();
  pending.set(code, request);
  // A failed chunk request can be retried (the provider offers Retry).
  request.catch(() => pending.delete(code));
  return request;
}

/** True once a language and its English fallback are ready to render. */
export function isLanguageLoaded(language: unknown): boolean {
  const code = loadedLanguage(language);
  return hasCatalogs(code) && hasCatalogs(FALLBACK_LANGUAGE);
}

/** Load a language and the English fallback used for any missing copy. */
export async function ensureLanguage(language: AppLanguage) {
  initI18n(language);
  const code = loadedLanguage(language);
  await Promise.all(
    code === FALLBACK_LANGUAGE
      ? [loadCatalogs(code)]
      : [loadCatalogs(code), loadCatalogs(FALLBACK_LANGUAGE)],
  );
}
