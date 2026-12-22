import test from "node:test";
import assert from "node:assert/strict";

import { collapsedLineBreaks, type LineShape } from "../lib/reading-line-breaks";
import { lineShape } from "../lib/reading-inline-markdown";

const collapsed = (...shapes: LineShape[]) => [...collapsedLineBreaks(shapes)].sort((a, b) => a - b);

test("a heading's own margin replaces the blank lines around it", () => {
  // # Title / blank / ## Part / blank / words / blank / ## Part / words
  assert.deepEqual(
    collapsed("spaced", "blank", "spaced", "blank", "text", "blank", "spaced", "text"),
    [0, 1, 2, 3, 4, 5, 6, 7],
  );
});

test("line breaks and blank lines between plain lines stay as written", () => {
  assert.deepEqual(collapsed("text", "text", "blank", "blank", "text"), [0]);
});

test("list items follow each other without a gap, and a gap before a list stays", () => {
  assert.deepEqual(collapsed("text", "blank", "block", "block", "blank", "text"), [0, 3, 4]);
});

test("a collapsed line leaves one gap behind, not two", () => {
  assert.deepEqual(collapsed("hidden", "blank", "text", "blank", "hidden", "blank", "text"), [
    0, 1, 2, 4, 5,
  ]);
  assert.deepEqual(collapsed("text", "hidden", "text", "blank", "hidden"), [0, 1, 3, 4]);
});

test("only a picture that can be shown counts as one", () => {
  const has = (name: string) => name === "source-a.png";
  assert.equal(lineShape("[图片 1: source-a.png]", has), "spaced");
  assert.equal(lineShape("[图片 2: source-b.png]", has), "text");
  assert.equal(lineShape("---", has), "spaced");
  assert.equal(lineShape("- 内膜", has), "block");
  assert.equal(lineShape("> 引文", has), "block");
  assert.equal(lineShape("线粒体", has), "text");
});
