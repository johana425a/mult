import assert from "node:assert/strict";
import test from "node:test";

import {
  attachmentRejectionText,
  selectAttachmentFiles,
} from "../features/chat/controllers/pending-attachments";

function file(name: string, size: number, type: string): File {
  return { name, size, type } as File;
}

test("attachment selection applies type, per-file, and total limits once", () => {
  const result = selectAttachmentFiles(
    [
      file("notes.txt", 4, "text/plain"),
      file("script.exe", 1, "application/x-msdownload"),
      file("large.pdf", 11, "application/pdf"),
      file("more.txt", 4, "text/plain"),
    ],
    3,
    { maxFileBytes: 10, maxTotalBytes: 10 },
  );

  assert.deepEqual(
    result.accepted.map((item) => item.name),
    ["notes.txt"],
  );
  assert.deepEqual(result.rejected, [
    { name: "script.exe", type: "application/x-msdownload", reason: "unsupported" },
    { name: "large.pdf", type: "application/pdf", reason: "too_large" },
    { name: "more.txt", type: "text/plain", reason: "quota" },
  ]);
});

test("an iPhone photo is refused with a way out, whatever Windows calls its type", () => {
  const t = (key: string, values?: Record<string, string>) =>
    key.replace("{{name}}", values?.name ?? "");
  const limits = { maxFileBytes: 10, maxTotalBytes: 100 };
  for (const type of ["image/heic", "image/heif", ""]) {
    const { accepted, rejected } = selectAttachmentFiles(
      [file("IMG_1.HEIC", 4, type), file("scan.tiff", 4, "image/tiff")],
      0,
      limits,
    );
    assert.deepEqual(accepted.map((item) => item.name), ["scan.tiff"]);
    assert.match(attachmentRejectionText(rejected[0], t), /HEIC.*IMG_1\.HEIC.*JPG/);
  }
});
