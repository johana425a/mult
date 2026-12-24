import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import path from "node:path";
import test from "node:test";
import { byNumber } from "../lib/natural-order";

// The service has the same lists in tests/test_names_in_order.py.
const lists: string[][] = JSON.parse(
  readFileSync(path.join(process.cwd(), "tests/fixtures/names-in-order.json"), "utf8"),
);

test("names stand in the order of their numbers, in figures and in words", () => {
  for (const names of lists) {
    for (const language of [undefined, "zh", "en"]) {
      const turned = [...names].reverse();
      assert.deepEqual(turned.sort((a, b) => byNumber(a, b, language)), names);
    }
  }
});

test("a number that is part of a word is a word", () => {
  assert.notEqual(byNumber("三羧酸循环", "3羧酸循环", "zh"), 0);
  assert.equal(byNumber("第一百零三节", "第103节", "zh"), 0);
});
