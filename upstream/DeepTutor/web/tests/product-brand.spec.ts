import { createInstance } from "i18next";
import { describe, expect, it } from "vitest";
import { brandAppCatalog, PRODUCT_NAME } from "../lib/product-brand";
import en from "../locales/en/app.json";
import zh from "../locales/zh/app.json";
import { APP_LANGUAGES } from "../i18n/languages";
import { coWriterSample } from "../app/(workspace)/co-writer/sampleTemplate";

describe("application brand boundaries", () => {
  it("brands ordinary product copy in every shipped language without renaming translation keys", () => {
    const shipped: Record<string, Record<string, string>> = { en, zh };
    expect(APP_LANGUAGES.map(({ code }) => code).sort()).toEqual(Object.keys(shipped).sort());
    for (const catalog of Object.values(shipped)) {
      const adapted = brandAppCatalog(catalog);
      expect(Object.keys(adapted)).toEqual(Object.keys(catalog));
      expect(adapted["Uploaded to DeepTutor"]).toContain(PRODUCT_NAME);
      expect(adapted["Welcome to DeepTutor"]).toContain(PRODUCT_NAME);
      expect(adapted["Only stable, published DeepTutor releases are considered."])
        .toEqual(catalog["Only stable, published DeepTutor releases are considered."]);
    }
  });

  it("leaves user values intact because branding precedes translation interpolation", async () => {
    const i18n = createInstance();
    await i18n.init({
      lng: "en", resources: { en: { translation: brandAppCatalog(en) } },
      keySeparator: false, interpolation: { escapeValue: false },
    });
    const key = "Stored at memory/backup/{{name}}. v2 starts fresh — interact with DeepTutor and click Update on each doc to build memory.";
    const result = i18n.t(key, { name: "DeepTutor_Introduction.pdf" });
    expect(result).toContain("memory/backup/DeepTutor_Introduction.pdf");
    expect(result).toContain("interact with DeepSteam");
    expect(i18n.t("{{name}} Exploring…", { name: "DeepTutor personal agent" }))
      .toContain("DeepTutor personal agent");
  });

  it("preserves upstream URLs, technical tokens, unlisted content and the source catalog", () => {
    const source = {
      "settings.agentSetup.prompt": "Configure DeepTutor. https://github.com/HKUDS/DeepTutor DeepTutorApp deeptutor DeepTutor/1 DeepTutor_Notes.md docs.DeepTutor.info DEEPTUTOR_HOME",
      "student quotation": "I use DeepTutor.",
      "e.g. HKUDS/DeepTutor": "e.g. HKUDS/DeepTutor",
    };
    const adapted = brandAppCatalog(source);
    expect(adapted["settings.agentSetup.prompt"])
      .toBe("Configure DeepSteam. https://github.com/HKUDS/DeepTutor DeepTutorApp deeptutor DeepTutor/1 DeepTutor_Notes.md docs.DeepTutor.info DEEPTUTOR_HOME");
    expect(adapted["student quotation"]).toBe("I use DeepTutor.");
    expect(adapted["e.g. HKUDS/DeepTutor"]).toBe("e.g. HKUDS/DeepTutor");
    expect(source["settings.agentSetup.prompt"]).toMatch(/^Configure DeepTutor\./);
  });

  it("brands new writing examples without a serializer that rewrites saved drafts", () => {
    expect(coWriterSample("en")).toContain("# DeepSteam Co-Writer");
    expect(coWriterSample("en")).toContain('"app_name": "DeepSteam"');
    expect(coWriterSample("en")).not.toContain("DeepTutor");
    expect(coWriterSample("zh-CN")).not.toContain("DeepTutor");
    // A Chinese page begins with a Chinese text.
    expect(coWriterSample("zh-CN")).toMatch(/^# 智能写作示例\n/);
    expect(coWriterSample(undefined)).toBe(coWriterSample("en"));
    expect(brandAppCatalog(en)["settings.agentSetup.prompt"])
      .toContain("https://github.com/HKUDS/DeepTutor");
  });
});
