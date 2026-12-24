import { readFileSync } from "node:fs";
import path from "node:path";
import i18n from "i18next";
import { beforeEach, describe, expect, it } from "vitest";
import en from "@/locales/en/standalone.json";
import zh from "@/locales/zh/standalone.json";
import { isKnownServiceMessage, SERVICE_MESSAGE_TEMPLATES, serviceMessage } from "@/lib/service-message";
import { sourceRangeLabel } from "@/lib/source-range";

beforeEach(async () => {
  await i18n.init({
    lng: "zh", fallbackLng: "en", ns: ["deepsteam"], keySeparator: false,
    interpolation: { escapeValue: false },
    resources: { en: { deepsteam: en }, zh: { deepsteam: zh } },
  });
});

describe("messages from the desktop's own services", () => {
  it("has both languages for every sentence with a changing part", () => {
    for (const key of SERVICE_MESSAGE_TEMPLATES) {
      expect((en as Record<string, string>)[key], key).toBeTruthy();
      expect((zh as Record<string, string>)[key], key).toMatch(/[\u3400-\u9fff]/);
    }
  });

  it("names no internal tool, field or code in either language", () => {
    const internal = /[a-z]+_[a-z]+|INCOMPLETE|\bVLM\b|\btier\b|\bcursor\b/;
    for (const [language, words] of Object.entries({ en, zh })) {
      for (const [key, value] of Object.entries(words)) {
        expect(value.replace(/\{\{\w+\}\}/g, ""), `${language}: ${key}`).not.toMatch(internal);
      }
    }
  });

  it.each([
    ["The classroom is ready to study. Create a video through its export menu.", "课堂已经可以学习。需要视频时，请使用课堂里的导出菜单。"],
    ["Generating outline 2/7, page 1/3: 糖酵解: 三步", "正在编写第 2 部分，共 7 部分（第 1/3 页）：糖酵解: 三步"],
    ["Checking the lesson against your material and goal (2/3)", "正在对照资料和学习目标检查整节课（第 2/3 遍）"],
    ["Retrying scene 1/4 content (4/6): ATP", "第 1 页的内容没有写好，正在重试（第 4/6 次）：ATP"],
    ["Completed 2/7 outlines; 3 pages generated", "已完成 2/7 部分，共 3 页"],
    ["TTS generation INCOMPLETE: 3 written, 8 speech actions left silent", "配音没有全部完成：已生成 3 段，还有 8 段没有声音，可以先看文字学习。"],
    ["The model service takes no more questions for the moment. The lesson goes on in about 27 seconds.", "模型服务暂时不接受更多提问，大约 27 秒后接着做这堂课。"],
    ["The model service does not answer. The lesson goes on in about 16 seconds.", "模型服务没有回应，大约 16 秒后接着做这堂课。"],
    ["TTS generation INCOMPLETE: 0 written, 4 speech actions left silent; The model wrote no usable quiz for this lesson, so it ends without one.; Pages that show only their key points, because the model did not write them in full: 2.",
      "配音没有全部完成：已生成 0 段，还有 4 段没有声音，可以先看文字学习。模型没有写出可用的小测，这堂课最后没有小测。有 2 页模型没能完整写好，只列出了要点。"],
    ["The model connection was interrupted. Check the network or proxy and retry; the selected model has not been changed. A partial response was retained; it was not automatically replayed.",
      "和模型服务的连接中断了。请检查网络或代理后再试。"],
    ["Materials cannot exceed 100 MB.", "资料不能超过 100 MB。"],
    ['"生化.zip" is not a ZIP archive, or it is damaged.', "“生化.zip”不是 ZIP 压缩包，或者已经损坏。"],
    ["Knowledge base '生化' already exists", "已经有叫“生化”的知识库了，请换个名字。"],
  ])("translates %s", (message, expected) => {
    expect(serviceMessage(message)).toBe(expected);
  });

  it("translates a known reason inside another message", () => {
    expect(serviceMessage("Material parsing failed: The file content is not a valid PDF."))
      .toBe("资料解析失败：文件内容不是有效的 PDF。");
  });

  it("gives one sentence for a failure that starts with a code", () => {
    const failure =
      "Error: SOURCE_CONTEXT_LIMIT: complete source and prompt need approximately 27698 input tokens, leaving no answer space in the selected model's 16384-token context.";
    expect(isKnownServiceMessage(failure)).toBe(true);
    expect(serviceMessage(failure)).toBe("这份资料对所选模型来说太长，一节课放不下。请缩小阅读范围，或者换一个上下文更大的模型。");
    expect(isKnownServiceMessage("Error: SOMETHING_ELSE: detail")).toBe(false);
  });

  it("says in the learner's language why the model service refused a lesson", () => {
    const source = readFileSync(path.resolve(process.cwd(), "../../../integration/model_failures.py"), "utf8");
    const sentences = [...source.matchAll(/(?:message=\(?|else\s+)'([A-Z][^']+\.)'/g)].map((match) => match[1]);
    expect(sentences.length).toBeGreaterThanOrEqual(10);
    for (const sentence of sentences) {
      const failure = `AI_RetryError: Failed after 3 attempts. Last error: ${sentence}`;
      expect(isKnownServiceMessage(failure), sentence).toBe(true);
      expect(serviceMessage(failure), sentence).not.toMatch(/[A-Za-z]{3}/);
    }
    expect(serviceMessage("AI_APICallError: The request exceeds the context window of the selected model. Its maximum context length is 20000 tokens."))
      .toContain("20000");
  });

  it("translates warnings that were joined, even when one holds a semicolon", () => {
    expect(serviceMessage("Some formulas remain unverified. Their original images are retained; missing expressions are not reconstructed.; TTS generation phase failed"))
      .toBe("部分公式还没有核对，原图已保留，缺少的式子没有补写。配音没有生成，可以先看文字学习");
    expect(serviceMessage("notes.md; TTS generation phase failed")).toBe("notes.md; 配音没有生成，可以先看文字学习");
  });

  it("keeps a message it does not know and hides local service addresses", () => {
    expect(serviceMessage("insufficient_quota: top up; then retry")).toBe("insufficient_quota: top up; then retry");
    expect(serviceMessage("connect failed http://127.0.0.1:3793/api")).toBe("connect failed DeepSteam classroom service/api");
  });

  it("leaves the English interface in English", async () => {
    await i18n.changeLanguage("en");
    expect(serviceMessage("Generating scene 2/7: Glycolysis")).toBe("Generating scene 2/7: Glycolysis");
  });
});

describe("the selected source range", () => {
  it("joins neighbouring lines and pages", () => {
    expect(sourceRangeLabel([1, 2, 3, 7].map(line_start => ({ line_start })))).toBe("第 1–3, 7 行");
    expect(sourceRangeLabel([{ line_start: 1, line_end: 4 }, { line_start: 5, line_end: 9 }])).toBe("第 1–9 行");
    expect(sourceRangeLabel([{ page: 12 }])).toBe("PDF 第 12 页");
  });

  it("names sheets, unknown positions and a missing range", () => {
    expect(sourceRangeLabel([{ sheet: "成绩" }, { sheet: "成绩" }, {}])).toBe("工作表 成绩, 文字节选");
    expect(sourceRangeLabel([])).toBe("当前文字节选");
  });
});
