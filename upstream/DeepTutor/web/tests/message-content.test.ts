import test from "node:test";
import assert from "node:assert/strict";
import { normalizeMessageContent, plainLine, truncateText } from "../lib/message-content";

test("normalizeMessageContent joins multimodal content parts", () => {
  assert.equal(
    normalizeMessageContent([
      { type: "text", text: "Here is the diagram" },
      { type: "image" },
    ]),
    "Here is the diagram [image]",
  );
});

test("normalizeMessageContent renders object payloads without React-unsafe objects", () => {
  assert.equal(
    normalizeMessageContent({ type: "custom", value: 42 }),
    '{"type":"custom","value":42}',
  );
});

test("truncateText preserves short strings and ellipsizes long strings", () => {
  assert.equal(truncateText("short", 10), "short");
  assert.equal(truncateText("abcdefghij", 5), "abcde\u2026");
});

test("plainLine shows a message without the marks of its Markdown", () => {
  assert.equal(
    plainLine("### 判断\n\n**标签掉了一半**：教材没有说。\n- 看 *重量*，见 [第 3 页](workspace://a_(1).pdf#page=3)\n> 先问老师 `box_id`"),
    "判断 标签掉了一半：教材没有说。 看 重量，见 第 3 页 先问老师 box_id",
  );
  // Cut off by the list that hands it over: the mark is never closed.
  assert.equal(plainLine("是**关键的一步，因为"), "是关键的一步，因为");
  // These are no marks.
  assert.equal(plainLine("2**10 = 1024，2 * 3 * 4 = 24，my_file_name.pdf"), "2**10 = 1024，2 * 3 * 4 = 24，my_file_name.pdf");
  assert.equal(plainLine("结果：```py\nprint(1)\n``` 完"), "结果： 完");
  assert.equal(plainLine("一二三四五六", 4), "一二三四…");
  assert.equal(plainLine(undefined), "");
});
