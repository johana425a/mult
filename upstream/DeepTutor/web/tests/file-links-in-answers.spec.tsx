import { readdirSync } from "node:fs";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";

import { InlineFileCardProvider } from "@/components/common/InlineFileCard";
import RichMarkdownRenderer from "@/components/common/RichMarkdownRenderer";
import SimpleMarkdownRenderer from "@/components/common/SimpleMarkdownRenderer";
import { initI18n } from "@/i18n/init";
import { APP_ADDRESSES } from "@/lib/markdown-file-link";

const outside = vi.hoisted(() => ({ copyText: vi.fn(async () => {}), notify: vi.fn() }));
vi.mock("@/lib/clipboard", () => ({ copyText: outside.copyText }));
vi.mock("@/lib/notifications", () => ({ notify: outside.notify }));

initI18n("en");
beforeEach(() => vi.clearAllMocks());

const RENDERERS = [
  ["simple", SimpleMarkdownRenderer],
  ["rich", RichMarkdownRenderer],
] as const;

it.each(
  RENDERERS.flatMap(([name, Renderer]) =>
    [
      ["index.html", "index.html"],
      ["./out/report.md", "./out/report.md"],
      ["<out/my report.md>", "out/my report.md"],
      ["src/app.py:42", "src/app.py:42"],
      ["app.py:42", "app.py:42"],
      ["D:/notes/plan.md", "D:/notes/plan.md"],
      ["D:\\notes\\计划.md", "D:\\notes\\计划.md"],
      ["file:///D:/notes/plan.md", "D:/notes/plan.md"],
      ["file:///home/me/plan.md", "/home/me/plan.md"],
      ["/home/me/plan.md", "/home/me/plan.md"],
    ].map(([target, path]) => [name, target, path, Renderer] as const),
  ),
)("%s: a link to the file %s stays on the page and copies its location", async (_name, target, path, Renderer) => {
  const { container } = render(<Renderer content={`Saved: [the file](${target}).`} />);
  expect(container.querySelector("a")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "the file" }));
  await waitFor(() => expect(outside.notify).toHaveBeenCalledWith("File location copied."));
  expect(outside.copyText).toHaveBeenCalledWith(path);
});

it.each(RENDERERS)("%s: addresses stay links", (_name, Renderer) => {
  for (const [target, href] of [
    ["https://example.com/a.md", "https://example.com/a.md"],
    ["www.example.com/a", "https://www.example.com/a"],
    ["mailto:me@example.com", "mailto:me@example.com"],
    ["/learning/books?book_id=1", "/learning/books?book_id=1"],
    ["/api/outputs/a.pdf", "/api/outputs/a.pdf"],
    ["#part", "#part"],
  ]) {
    const { container, unmount } = render(<Renderer content={`[the link](${target})`} />);
    expect(container.querySelector("a")?.getAttribute("href")).toBe(href);
    unmount();
  }
});

it.each(RENDERERS)("%s: a refused address is no link to this page", (_name, Renderer) => {
  // An empty `href` is the current page: a click loaded it again.
  const { container } = render(<Renderer content="[the link](javascript:alert(1))" />);
  expect(container.textContent).toContain("the link");
  expect(container.querySelector("a[href]")).toBeNull();
});

it("opens a file of this message, also when the model wrote its full path", () => {
  const onOpen = vi.fn();
  const file = {
    type: "document", origin: "workspace" as const, filename: "report.pdf",
    relative_path: "out/report.pdf", url: "/api/workspace-items/w/i",
  };
  render(
    <InlineFileCardProvider attachments={[file]} onOpen={onOpen}>
      <SimpleMarkdownRenderer content="[the report](D:\work\out\report.pdf)" />
    </InlineFileCardProvider>,
  );
  fireEvent.click(screen.getByRole("button", { name: "report.pdf" }));
  expect(onOpen).toHaveBeenCalledWith(file);
  expect(outside.copyText).not.toHaveBeenCalled();
});

it("says so when the location could not be copied", async () => {
  outside.copyText.mockRejectedValueOnce(new Error("no clipboard"));
  render(<SimpleMarkdownRenderer content="[the file](a.md)" />);
  fireEvent.click(screen.getByRole("button", { name: "the file" }));
  await waitFor(() =>
    expect(outside.notify).toHaveBeenCalledWith("The file location could not be copied.", { tone: "error" }),
  );
});

it("knows every address of the app", () => {
  const below = (folder: string): string[] =>
    readdirSync(folder, { withFileTypes: true })
      .filter((entry) => entry.isDirectory())
      .flatMap((entry) => (entry.name.startsWith("(") ? below(`${folder}/${entry.name}`) : [entry.name]));
  expect([...APP_ADDRESSES].sort()).toEqual([...new Set(below("app"))].sort());
});
