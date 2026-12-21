import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import path from "node:path";
import test from "node:test";

import { accountRoleLabelKey } from "../lib/account-role";
import { APP_LANGUAGES } from "../i18n/languages";

test("all account roles retain distinct display labels", () => {
  assert.equal(accountRoleLabelKey("admin"), "Admin");
  assert.equal(accountRoleLabelKey("teacher"), "Teacher");
  assert.equal(accountRoleLabelKey("student"), "Student");
  assert.equal(accountRoleLabelKey("user"), "User");

  // Every interface locale the app ships (en, zh); retired catalogs are gone.
  assert.deepEqual(APP_LANGUAGES.map(({ code }) => code), ["en", "zh"]);
  for (const { code: language } of APP_LANGUAGES) {
    const labels = JSON.parse(
      readFileSync(path.resolve(process.cwd(), `locales/${language}/app.json`), "utf8"),
    ) as Record<string, string>;
    for (const role of ["Teacher", "Student"]) {
      assert.ok(labels[role], `${language} is missing ${role}`);
      assert.notEqual(labels[role], labels.User, `${language} displays ${role} as User`);
    }
  }
});
