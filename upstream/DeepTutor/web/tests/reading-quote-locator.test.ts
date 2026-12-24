import assert from "node:assert/strict";
import test from "node:test";

import { findQuoteRange } from "@/lib/reading-quote-locator";

// How pdf.js cuts a line with an exponent: the raised part is a span of its own.
const LINE = ["Kd = 3.2 × 10", "−8", " mol/L，每毫升 10", "6", " 个细胞。"];

function found(quote: string): string | null {
  const range = findQuoteRange(LINE, quote);
  if (!range) return null;
  return LINE.map((text, index) => {
    if (index < range.start.segment || index > range.end.segment) return "";
    const from = index === range.start.segment ? range.start.offset : 0;
    const to = index === range.end.segment ? range.end.offset : text.length;
    return text.slice(from, to);
  }).join("");
}

test("a quote with exponents is found on the page that draws them as plain digits", () => {
  assert.equal(found("Kd = 3.2 × 10⁻⁸ mol/L"), "Kd = 3.2 × 10−8 mol/L");
  assert.equal(found("每毫升 10⁶ 个细胞"), "每毫升 106 个细胞");
});

test("the plain form of the same quote is still found", () => {
  assert.equal(found("Kd = 3.2 × 10-8 mol/L"), "Kd = 3.2 × 10−8 mol/L");
});

test("a formula with lowered numbers is found where they are plain ones", () => {
  const page = ["反应生成 H", "2", "SO", "4", "，而 SO₄²⁻ 不变。"];
  const range = findQuoteRange(page, "生成 H₂SO₄");
  assert.deepEqual([range?.start.segment, range?.end.segment], [0, 3]);
  assert.equal(findQuoteRange(page, "SO42-")?.start.segment, 4);
});

test("another number is not taken for the exponent", () => {
  assert.equal(found("每毫升 10⁷ 个细胞"), null);
});
