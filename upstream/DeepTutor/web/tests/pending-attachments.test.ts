import assert from "node:assert/strict";
import test from "node:test";

import {
  attachmentRejectionText,
  readAttachmentFiles,
  selectAttachmentFiles,
} from "../features/chat/controllers/pending-attachments";

const MB = 1024 ** 2;

function file(name: string, megabytes: number, type: string): File {
  return { name, size: megabytes * MB, type } as File;
}

test("attachment selection applies type, per-file, and total limits once", () => {
  const result = selectAttachmentFiles(
    [
      file("notes.txt", 4, "text/plain"),
      file("script.exe", 1, "application/x-msdownload"),
      file("large.pdf", 11, "application/pdf"),
      file("more.txt", 4, "text/plain"),
      file("small.txt", 2, "text/plain"),
    ],
    3 * MB,
    { maxFileBytes: 10 * MB, maxTotalBytes: 10 * MB },
  );

  assert.deepEqual(
    result.accepted.map((item) => item.name),
    ["notes.txt", "small.txt"],
  );
  assert.deepEqual(result.rejected, [
    { name: "script.exe", type: "application/x-msdownload", reason: "unsupported" },
    { name: "large.pdf", type: "application/pdf", reason: "too_large", limit: "10 MB" },
    { name: "more.txt", type: "text/plain", reason: "quota", limit: "10 MB" },
  ]);
});

test("an iPhone photo is refused with a way out, whatever Windows calls its type", () => {
  const t = (key: string, values?: Record<string, string>) =>
    key.replace("{{name}}", values?.name ?? "");
  const limits = { maxFileBytes: 10 * MB, maxTotalBytes: 100 * MB };
  for (const type of ["image/heic", "image/heif", ""]) {
    const { accepted, rejected } = selectAttachmentFiles(
      [file("IMG_1.HEIC", 4, type), file("scan.tiff", 4, "image/tiff")],
      0,
      limits,
    );
    assert.deepEqual(accepted.map((item) => item.name), ["scan.tiff"]);
    assert.match(attachmentRejectionText(rejected, t), /HEIC.*IMG_1\.HEIC.*JPG/);
  }
});

test("one file that cannot be read takes none of the others with it", async () => {
  const { attachments, rejected } = await readAttachmentFiles(
    [file("a.txt", 1, "text/plain"), file("gone.pdf", 1, "application/pdf"), file("b.txt", 1, "text/plain")],
    async ({ name }) => {
      if (name === "gone.pdf") throw new Error("NotFoundError");
      return name;
    },
  );
  assert.deepEqual(attachments, ["a.txt", "b.txt"]);
  assert.deepEqual(rejected, [{ name: "gone.pdf", type: "application/pdf", reason: "unreadable" }]);
});

test("the refused files are named together, at most three for each reason", () => {
  const t = (key: string, values?: Record<string, string>) =>
    key === "source list separator" ? ", " : key.replace("{{name}}", values?.name ?? "").replace("{{limit}}", values?.limit ?? "");
  const refused = (name: string, reason: "too_large" | "unreadable") => ({ name, type: "text/plain", reason, limit: "20 MB" });
  assert.match(
    attachmentRejectionText([refused("a.pdf", "too_large"), refused("b.pdf", "too_large")], t),
    /^Too large to attach: a\.pdf, b\.pdf\. .* at most 20 MB\. .*Immersive reading/,
  );
  const many = attachmentRejectionText(
    [
      ...["1.pdf", "2.pdf", "3.pdf", "4.pdf"].map((name) => refused(name, "too_large")),
      refused("gone.pdf", "unreadable"),
    ],
    t,
  );
  assert.match(many, /^Too large to attach: 1\.pdf, 2\.pdf, 3\.pdf…\. .* gone\.pdf could not be read/);
});
