import assert from "node:assert/strict";
import test from "node:test";

import {
  applyTextFormat,
  type TextFormat,
} from "../features/co-writer/model/formatting";

const bold: TextFormat = { kind: "wrap", before: "**", after: "**" };
const italic: TextFormat = { kind: "wrap", before: "*", after: "*" };
const line = (prefix: string): TextFormat => ({ kind: "line", prefix });

/** `[` and `]` mark the selection, `|` a cursor. */
function run(marked: string, format: TextFormat): string {
  const cursor = marked.indexOf("|");
  const start = cursor >= 0 ? cursor : marked.indexOf("[");
  const end = cursor >= 0 ? cursor : marked.indexOf("]") - 1;
  const content = marked.replace(/[[\]|]/g, "");
  const next = applyTextFormat(content, start, end, format);
  const { selectionStart: a, selectionEnd: b } = next;
  return a === b
    ? `${next.content.slice(0, a)}|${next.content.slice(a)}`
    : `${next.content.slice(0, a)}[${next.content.slice(a, b)}]${next.content.slice(b)}`;
}

test("a format keeps the selected text", () => {
  assert.equal(run("细胞[膜]很薄", bold), "细胞**[膜]**很薄");
  assert.equal(run("a[ word ]b", bold), "a **[word]** b");
  for (const format of [
    bold,
    line("# "),
    line("- "),
    { kind: "fence", before: "$$", after: "$$" },
    { kind: "address", before: "![", url: "https://" },
    { kind: "block", text: "---" },
  ] as TextFormat[]) {
    const result = applyTextFormat("线粒体", 0, 3, format).content;
    assert.match(result, /线粒体/, JSON.stringify(format));
  }
});

test("pressing the same format again takes it off", () => {
  assert.equal(run("细胞**[膜]**很薄", bold), "细胞[膜]很薄");
  assert.equal(run("细胞[**膜**]很薄", bold), "细胞[膜]很薄");
  assert.equal(run("|# 标题", line("# ")), "|标题");
  assert.equal(run("[- a\n- b]", line("- ")), "[a\nb]");
});

test("italic does not mistake bold marks for its own", () => {
  assert.equal(run("**[膜]**", italic), "***[膜]***");
});

test("without a selection the cursor waits between the marks", () => {
  assert.equal(run("a|", bold), "a**|**");
  assert.equal(
    run("|", { kind: "fence", before: "$$", after: "$$" }),
    "$$\n|\n$$\n",
  );
});

test("a heading marks its line instead of splitting it", () => {
  assert.equal(run("线粒|体", line("# ")), "# 线粒|体");
  assert.equal(run("## 线粒|体", line("# ")), "# 线粒|体");
});

test("a list marks every selected line and counts them", () => {
  assert.equal(run("[a\n\nb]", line("1. ")), "[1. a\n\n2. b]");
  assert.equal(run("[- a\n- b]", line("- [ ] ")), "[- [ ] a\n- [ ] b]");
  // Up to the start of the next line: that line is not part of it.
  assert.equal(
    applyTextFormat("a\nb", 0, 2, line("- ")).content,
    "- a\nb",
  );
});

test("a link takes the selected words and waits for the address", () => {
  const link: TextFormat = { kind: "address", before: "[", url: "https://" };
  const next = applyTextFormat("看这里", 1, 3, link);
  assert.equal(next.content, "看[这里](https://)");
  assert.equal(
    next.content.slice(next.selectionStart, next.selectionEnd),
    "https://",
  );
  const empty = applyTextFormat("", 0, 0, link);
  assert.equal(empty.content, "[](https://)");
  assert.equal(empty.selectionStart, 1);
});

test("a sample stands on lines of its own and splits nothing", () => {
  const rule: TextFormat = { kind: "block", text: "---" };
  assert.equal(run("前|后\n下一行", rule), "前后\n\n---|\n\n下一行");
  assert.equal(run("前\n\n|", rule), "前\n\n---|\n");
  // Directly under a line, "---" would turn that line into a heading.
  assert.equal(run("前\n|", rule), "前\n\n---|\n");
});
