import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import path from "node:path";
import test from "node:test";

const read = (file: string) => readFileSync(path.join(process.cwd(), file), "utf8");

test("language catalogs are lazy chunks, not part of the root app shell", () => {
  const init = read("i18n/init.ts");
  // A static import of a catalog puts every language into every page's first scripts.
  assert.doesNotMatch(init, /^import\s[^;]*from\s+["']@\/locales\//m);
  for (const language of ["en", "zh"]) {
    for (const catalog of ["app", "standalone"]) {
      assert.match(init, new RegExp(`import\\("@/locales/${language}/${catalog}\\.json"\\)`));
    }
  }
});

test("the provider waits for the language and its English fallback", () => {
  const provider = read("i18n/I18nProvider.tsx");
  assert.match(provider, /isLanguageLoaded\(nextLang\)/);
  assert.match(read("i18n/init.ts"), /loadCatalogs\(FALLBACK_LANGUAGE\)/);
});
