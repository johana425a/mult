import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import test from "node:test";

import { previewKindFor } from "../components/chat/preview/previewerFor";

test("video attachments use the native video preview", () => {
  assert.equal(previewKindFor({ filename: "lesson.mp4" }), "video");
  assert.equal(
    previewKindFor({
      filename: "generated-file",
      mimeType: "video/webm",
    }),
    "video",
  );
  assert.equal(previewKindFor({ filename: "clip.MOV" }), "video");
});

test("a book shows the text that the assistant reads; its pages are in the reader", () => {
  assert.equal(previewKindFor({ filename: "课本.epub" }), "extracted-text");
  assert.equal(previewKindFor({ filename: "book", mimeType: "application/epub+zip" }), "extracted-text");
});

test("every place that opens a file draws every kind of preview", () => {
  const read = (path: string) => readFileSync(join(process.cwd(), path), "utf8");
  const type = read("components/chat/preview/previewerFor.ts").match(/export type PreviewKind =([^;]+);/);
  const kinds = [...(type?.[1] ?? "").matchAll(/"([a-z-]+)"/g)].map((match) => match[1]);
  assert.ok(kinds.length > 10);
  for (const page of [
    "components/chat/home/SessionViewerPanel.tsx",
    "components/chat/preview/FilePreviewDrawer.tsx",
    "components/knowledge/KbFilePreview.tsx",
  ]) {
    const source = read(page);
    const missing = kinds.filter((kind) => kind !== "fallback" && !source.includes(`"${kind}"`));
    assert.deepEqual(missing, [], page);
  }
});

test("Office attachments retain their format-specific fallback renderers", () => {
  assert.equal(previewKindFor({ filename: "report.DOCX" }), "docx");
  assert.equal(previewKindFor({ filename: "report.docm" }), "docx");
  assert.equal(
    previewKindFor({
      filename: "attachment",
      mimeType:
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    }),
    "docx",
  );

  assert.equal(previewKindFor({ filename: "slides.pptx" }), "office-text");
  assert.equal(previewKindFor({ filename: "slides.ppt" }), "office-text");
  assert.equal(previewKindFor({ filename: "legacy.doc" }), "office-text");

  assert.equal(previewKindFor({ filename: "budget.XLSX" }), "xlsx");
  assert.equal(previewKindFor({ filename: "budget.xlsm" }), "xlsx");
  assert.equal(previewKindFor({ filename: "legacy.xls" }), "office-text");
});
