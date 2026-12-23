import { render, screen } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";

import MarkdownPreview from "@/components/chat/preview/previewers/MarkdownPreview";
import { useTextSource } from "@/components/chat/preview/previewers/useTextSource";

const fixture = vi.hoisted(() => ({ apiFetch: vi.fn() }));
vi.mock("@/lib/api", () => ({ apiFetch: fixture.apiFetch }));
vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key, i18n: { language: "en" } }),
}));

const FILE = "/files/attachments/s1/a1/notes.txt?dt_workspace=source";
// "光合作用" as a Chinese Windows saves it without Unicode.
const OLDER = new Uint8Array([0xb9, 0xe2, 0xba, 0xcf, 0xd7, 0xf7, 0xd3, 0xc3]);

function Preview() {
  const state = useTextSource(FILE, "notes.txt");
  return <p>{state.kind === "ready" ? state.text : state.kind}</p>;
}

const asked = () =>
  fixture.apiFetch.mock.calls.map(([address]) => new URL(address, window.location.origin));

beforeEach(() => fixture.apiFetch.mockReset());

it("shows a text file in UTF-8 without asking twice, and hides its byte order mark", async () => {
  fixture.apiFetch.mockResolvedValue(new Response("\ufeff光合作用"));
  render(<Preview />);
  expect((await screen.findByText("光合作用")).textContent).toBe("光合作用");
  expect(fixture.apiFetch).toHaveBeenCalledOnce();
});

it("has a file in an older encoding read by the service", async () => {
  fixture.apiFetch.mockResolvedValueOnce(new Response(OLDER)).mockResolvedValueOnce(new Response("光合作用"));
  render(<Preview />);
  expect(await screen.findByText("光合作用")).toBeInTheDocument();
  const [, second] = asked();
  expect(second.pathname).toBe("/api/file-preview/text");
  expect(second.searchParams.get("source")).toBe(FILE);
  expect(second.searchParams.get("dt_workspace")).toBe("source");
});

it("does the same for a note in Markdown", async () => {
  fixture.apiFetch.mockResolvedValueOnce(new Response(OLDER)).mockResolvedValueOnce(new Response("# 光合作用"));
  render(<MarkdownPreview url={FILE} filename="notes.md" />);
  expect(await screen.findByRole("heading", { name: "光合作用" })).toBeInTheDocument();
});

it("says that the file did not load when the service cannot read it either", async () => {
  fixture.apiFetch.mockResolvedValueOnce(new Response(OLDER)).mockResolvedValueOnce(new Response("", { status: 422 }));
  render(<Preview />);
  expect(await screen.findByText("error")).toBeInTheDocument();
});
