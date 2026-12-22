import { describe, expect, it } from "vitest";

import { passagePrompts, translationTarget } from "@/lib/reading-passage-prompts";

describe("translationTarget", () => {
  it("translates into the learner's language unless the passage is in it", () => {
    expect(translationTarget("the slope of the line", "zh-CN")).toBe("zh");
    expect(translationTarget("直线的斜率", "zh")).toBe("en");
    expect(translationTarget("the slope of the line", "en")).toBe("zh");
    expect(translationTarget("直线的斜率", "en")).toBe("en");
    expect(translationTarget("the slope of the line", "fr")).toBe("fr");
  });

  it("does not take Japanese for Chinese", () => {
    expect(translationTarget("線の傾きについて", "zh")).toBe("zh");
  });
});

describe("passagePrompts", () => {
  it("names the language in the words of the interface", () => {
    const message = (passage: string, language: string) =>
      passagePrompts(passage, language, ((key: string, values?: { language?: string }) =>
        values ? `${key} ${values.language}` : key) as never)
        .find((prompt) => prompt.key === "translate")?.message;
    expect(message("the slope of the line", "zh")).toContain("中文");
    expect(message("直线的斜率", "zh")).toContain("英语");
    expect(message("直线的斜率", "en")).toContain("English");
  });
});
