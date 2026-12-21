import { expect, it } from "vitest";

import { ensureLanguage, initI18n } from "@/i18n/init";

it("uses English copy for a missing French translation", async () => {
  const i18n = initI18n("fr");
  await ensureLanguage("fr");
  await i18n.changeLanguage("fr");

  expect(i18n.t("common.save")).toBe("Save");
});

it("uses Chinese copy when a translation exists", async () => {
  const i18n = initI18n("zh");
  await ensureLanguage("zh");
  await i18n.changeLanguage("zh");

  expect(i18n.t("common.save")).toBe("保存");
});
