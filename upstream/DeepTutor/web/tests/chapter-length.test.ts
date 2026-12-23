import test from "node:test";
import assert from "node:assert/strict";

import { chapterLengthText, readChapterLength } from "../lib/chapter-length";

test("a length is read the way learners write it", () => {
  for (const [typed, length] of [
    ["600–800", [600, 800]],
    ["600-800字", [600, 800]],
    ["600 到 800 字", [600, 800]],
    ["６００〜８００字", [600, 800]],
    ["1,200", [1200, 1200]],
    ["1,000-1,200 words", [1000, 1200]],
    ["about 700 words", [700, 700]],
    ["600-", [600, 0]],
    ["–800", [0, 800]],
  ] as const) {
    assert.deepEqual(readChapterLength(typed), length, typed);
  }
  assert.equal(readChapterLength(""), null);
  assert.equal(readChapterLength("short"), null);
});

test("what the field shows is read as the same length", () => {
  for (const length of [[600, 800], [700, 700], [0, 800], [600, 0]] as [number, number][]) {
    assert.deepEqual(readChapterLength(chapterLengthText(length)), length);
  }
  assert.equal(chapterLengthText(null), "");
  assert.equal(chapterLengthText(undefined), "");
});
