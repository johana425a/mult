import assert from "node:assert/strict";
import test from "node:test";

import { readPages, writePages } from "@/lib/page-list";

test("pages are written as people write them", () => {
  assert.equal(writePages([]), "");
  assert.equal(writePages([3, 1, 2, 9, 2]), "1–3, 9");
  assert.equal(writePages([4, 5, 7], "、"), "4–5、7");
});

test("pages are read from every way of writing them", () => {
  for (const text of ["3, 5-8", "第 3、5–8 页", "３，５～８", "p. 3; 5 to 8", "第3页，第5页到第8页", "8-5 3"])
    assert.deepEqual(readPages(text, 20), [3, 5, 6, 7, 8], text);
  assert.deepEqual(readPages(writePages([1, 2, 30]), 30), [1, 2, 30]);
});

test("a page that the document does not have is not chosen", () => {
  assert.deepEqual(readPages("0, 19-40, 77", 20), [19, 20]);
  assert.deepEqual(readPages("2-99999999999999999999", 3), [2, 3]);
  assert.deepEqual(readPages("the introduction", 20), []);
});

test("a range on its way does not choose the pages before it", () => {
  assert.deepEqual(readPages("12-", 40), [12]);
  assert.deepEqual(readPages("12-3", 40), [12]);
  assert.deepEqual(readPages("12-30", 40).length, 19);
});
