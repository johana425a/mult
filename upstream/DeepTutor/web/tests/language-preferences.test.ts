import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";

import { resolveResponseLanguage } from "../context/app-shell-storage";
import { APP_LANGUAGES, DEFAULT_APP_LANGUAGE, isAppLanguage, normalizeLanguage } from "../i18n/languages";

test("the locale registry accepts every supported language", () => {
  assert.deepEqual(APP_LANGUAGES.map(({ code }) => code), ["en", "zh"]);
  for (const { code } of APP_LANGUAGES) assert.equal(isAppLanguage(code), true);
  assert.equal(isAppLanguage("xx"), false);
  assert.equal(normalizeLanguage("en-GB"), "en");
  assert.equal(normalizeLanguage("en_US"), "en");
  assert.equal(normalizeLanguage("English"), "en");
  assert.equal(normalizeLanguage("zh-CN"), "zh");
  assert.equal(normalizeLanguage("zh_TW"), "zh");
  assert.equal(normalizeLanguage("Chinese"), "zh");
  // Retired interface catalogs are no longer accepted as interface locales.
  for (const retired of ["fr", "de", "uk", "pl", "uk-UA", "fr-FR", "de-AT", "pl-PL", "Polish"]) {
    assert.equal(isAppLanguage(retired), false, retired);
    assert.equal(normalizeLanguage(retired), DEFAULT_APP_LANGUAGE, retired);
  }
});

test("response language remains independent from the interface language", () => {
  assert.equal(resolveResponseLanguage("zh", "en"), "zh");
  assert.equal(resolveResponseLanguage("en", "zh"), "en");
  assert.equal(resolveResponseLanguage("fr", "en"), "fr");
  assert.equal(resolveResponseLanguage("en", "fr"), "en");
  assert.equal(resolveResponseLanguage("uk", "en"), "uk");
  assert.equal(resolveResponseLanguage("en", "uk"), "en");
});

test("response language accepts and normalizes the extended registry", () => {
  assert.equal(resolveResponseLanguage("ja", "en"), "ja");
  assert.equal(resolveResponseLanguage("zh-tw", "en"), "zh-tw");
  assert.equal(resolveResponseLanguage("Japanese", "en"), "ja");
  assert.equal(resolveResponseLanguage("zh-cn", "en"), "zh");
  assert.equal(resolveResponseLanguage("pt-BR", "en"), "pt");
  assert.equal(resolveResponseLanguage("ms-MY", "en"), "ms");
  assert.equal(resolveResponseLanguage("Malay", "en"), "ms");
  assert.equal(resolveResponseLanguage("klingon", "zh"), "zh");
});

test("legacy settings inherit the interface language when response language is missing", () => {
  assert.equal(resolveResponseLanguage(null, "zh"), "zh");
  assert.equal(resolveResponseLanguage(undefined, "en"), "en");
  assert.equal(resolveResponseLanguage(null, "fr"), "fr");
  assert.equal(resolveResponseLanguage(null, "uk"), "uk");
});
