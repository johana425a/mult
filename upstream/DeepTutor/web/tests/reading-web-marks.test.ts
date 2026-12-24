import assert from "node:assert/strict";
import test from "node:test";

import { markdownWords } from "@/lib/markdown-words";
import type { AnnotationItem } from "@/lib/reading-api";
import { resolveTextSelectors } from "@/lib/reading-w3c-annotations";

// A web page is kept as Markdown and shown without its signs.
const SHOWN = "酶动力学\n米氏常数 Km 是反应速率达到最大速率一半时的底物浓度，Vec<T> 与 2*3 无关。\n第一条\n第二条\n";

function marked(quote: string, selectors: AnnotationItem["selectors"] = []): string | null {
  const found = resolveTextSelectors(SHOWN, { quote, selectors });
  const place = found?.find((selector) => selector.type === "TextPositionSelector");
  return place?.type === "TextPositionSelector" ? SHOWN.slice(place.start, place.end) : null;
}

test("what the learner marked on a web page is found where it was", () => {
  const start = SHOWN.indexOf("底物浓度");
  const place = { type: "TextPositionSelector" as const, start, end: start + 4 };
  assert.equal(marked("底物浓度", [{ type: "TextQuoteSelector", exact: "底物浓度", prefix: "", suffix: "" }, place]), "底物浓度");
});

test("a quotation of the assistant is found although it brings the signs of the Markdown along", () => {
  assert.equal(marked("米氏常数 **Km** 是反应速率"), "米氏常数 Km 是反应速率");
  assert.equal(marked("一半时的[底物浓度](https://x.test/s)，Vec\\<T> 与 2\\*3"), "一半时的底物浓度，Vec<T> 与 2*3");
  assert.equal(marked("这句话不在页面上"), null);
});

test("the words of a line are those that Markdown shows", () => {
  assert.equal(markdownWords("**第一章** [细胞](https://x.test/1) 的 `结构` ~~与~~ *功能*"), "第一章 细胞 的 结构 与 功能");
  assert.equal(markdownWords("C\\# 与 5 * 3，snake_case，***又粗又斜***"), "C# 与 5 * 3，snake_case，又粗又斜");
});
