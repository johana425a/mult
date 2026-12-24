import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import FileDropZone from "@/components/knowledge/FileDropZone";
import KbImportReport, { worthTelling } from "@/components/knowledge/KbImportReport";
import KbUpdateHistory from "@/components/knowledge/KbUpdateHistory";
import zh from "@/locales/zh/app.json";

const words = zh as Record<string, string>;
vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string, values: Record<string, unknown> = {}) =>
      (words[key] ?? key).replace(/{{(\w+)}}/g, (_, name) => String(values[name])),
  }),
}));

afterEach(cleanup);

const quiet = { duplicates: [], renamed: [], rejected: [] };

it("says nothing about an upload that went as expected", () => {
  expect(worthTelling(undefined)).toBe(false);
  expect(worthTelling(quiet)).toBe(false);
  expect(worthTelling({ ...quiet, duplicates: ["课件.pdf"] })).toBe(true);
});

it("names what was kept beside another file, and what was not taken and why", () => {
  const close = vi.fn();
  render(
    <KbImportReport
      report={{
        duplicates: ["目录.txt"],
        renamed: [{ path: "第一章/课件 (2).pdf", conflicts_with: "第一章/课件.pdf" }],
        rejected: [
          { file: "旧课件.ppt", reason: "unsupported" },
          { file: "去年.zip", reason: "nested_archive" },
        ],
      }}
      onClose={close}
    />,
  );
  const notice = screen.getByRole("status").textContent ?? "";
  expect(notice).toContain("第一章/课件 (2).pdf");
  expect(notice).toContain("旧课件.ppt — 这是旧版 Office 格式");
  expect(notice).toContain("去年.zip — 压缩包里的压缩包");
  expect(notice).toMatch(/1 个文件/);
  fireEvent.click(screen.getByRole("button"));
  expect(close).toHaveBeenCalled();
});

it("does not hide an old .ppt in the chooser, and leaves out Word's own marks of a folder", () => {
  const change = vi.fn();
  const { container } = render(
    <FileDropZone
      files={[]}
      onChange={change}
      uploadPolicy={{ extensions: [".docx"], accept: ".docx", max_file_size_bytes: 1024 }}
    />,
  );
  const [files, folder] = container.querySelectorAll("input");
  expect(files.accept.split(",")).toEqual(expect.arrayContaining([".docx", ".ppt", ".doc", ".rar"]));
  fireEvent.change(folder, {
    target: { files: ["课件.docx", "~$课件.docx", "desktop.ini"].map((name) => new File(["x"], name)) },
  });
  expect(change.mock.calls[0][0].map((file: File) => file.name)).toEqual(["课件.docx"]);
});

it("names what was done in the history without the internal name of the knowledge base", () => {
  render(
    <KbUpdateHistory
      entries={[
        {
          id: "1",
          taskId: "1",
          kind: "upload",
          label: "Upload to account:kb:生化",
          status: "completed",
          startedAt: 1,
          completedAt: 2,
          logTail: [],
        },
      ]}
      onClear={vi.fn()}
    />,
  );
  expect(screen.getByText("上传文档")).toBeTruthy();
  expect(document.body.textContent).not.toContain("account:kb");
});
