import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { MaterialLibraryPage } from "@/components/reading/library/MaterialLibrary";
import { ReadingLibraryPage } from "@/components/reading/library/ReadingLibrary";
import { initI18n } from "@/i18n/init";

initI18n("en");
const mock = vi.hoisted(() => ({ library: vi.fn(), remove: vi.fn(), router: { push: vi.fn(), replace: vi.fn() } }));
vi.mock("next/navigation", () => ({
  useRouter: () => mock.router,
  usePathname: () => "/learning/reading",
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock("@/lib/learning-library", async (original) => ({
  ...(await original<typeof import("@/lib/learning-library")>()),
  learningLibrary: mock.library,
}));
vi.mock("@/lib/reading-workspace-api", async (original) => ({
  ...(await original<typeof import("@/lib/reading-workspace-api")>()),
  deleteReadingMaterial: mock.remove,
}));

const lecture = {
  material_id: "m1",
  title: "Lecture 4",
  filename: "lecture-4.m4a",
  source_kind: "audio",
  source_url: "",
  render_mode: "audio",
  mime: "audio/mp4",
  status: "processing",
  progress: 15,
  error_code: "",
  collections: [],
  size_bytes: 10,
  unit_count: 0,
  duration_seconds: 1500,
  updated_at: 1,
  content_workspace_id: "",
};
const collection = {
  workspace_id: "w1",
  title: "Biochemistry",
  description: "",
  updated_at: 1,
  tabs: [{ material: { ...lecture, material_id: "m2", title: "Glycolysis", status: "ready" } }],
  content_workspace_id: "",
};
let shown: Record<string, unknown>;

beforeEach(() => {
  vi.useFakeTimers();
  shown = lecture;
  mock.library.mockReset();
  mock.library.mockImplementation(async (kind: string) => ({
    items: kind === "materials" ? [shown] : [collection],
    unavailable_workspaces: [],
    can_create: true,
  }));
});
afterEach(() => vi.useRealTimers());

const after = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));

it("shows how far a lecture is, until it is ready", async () => {
  render(<ReadingLibraryPage />);
  await after(200);
  expect(screen.getByText("15%")).toBeInTheDocument();

  shown = { ...lecture, progress: 62 };
  await after(2500);
  expect(screen.getByText("62%")).toBeInTheDocument();

  shown = { ...lecture, status: "ready", progress: 100 };
  await after(2500);
  expect(screen.queryByText(/Preparing/)).toBeNull();

  const asked = mock.library.mock.calls.length;
  await after(60_000);
  expect(mock.library).toHaveBeenCalledTimes(asked);
});

it("says nothing when one look in between fails", async () => {
  render(<ReadingLibraryPage />);
  await after(200);
  mock.library.mockRejectedValueOnce(new Error("fetch failed"));
  await after(2500);
  expect(screen.queryByRole("alert")).toBeNull();
  shown = { ...lecture, progress: 62 };
  await after(2500);
  expect(screen.getByText("62%")).toBeInTheDocument();
});

it("follows a lecture in the list of all materials too", async () => {
  render(<MaterialLibraryPage />);
  await after(200);
  expect(screen.getByText(/15%/)).toBeInTheDocument();
  shown = { ...lecture, status: "ready", progress: 100 };
  await after(2500);
  expect(screen.queryByText(/15%/)).toBeNull();
});

it("finds a collection by what is in it, without asking again", async () => {
  shown = { ...lecture, status: "ready" };
  render(<ReadingLibraryPage />);
  await after(200);
  const asked = mock.library.mock.calls.length;
  const field = screen.getByPlaceholderText("Search collections and materials");

  fireEvent.change(field, { target: { value: "glyco " } });
  await after(200);
  expect(screen.getByText("Biochemistry")).toBeInTheDocument();

  fireEvent.change(field, { target: { value: "Genetics" } });
  await after(200);
  expect(screen.queryByText("Biochemistry")).toBeNull();
  expect(mock.library).toHaveBeenCalledTimes(asked);
});

it("lets go of an address that never can be read", async () => {
  mock.remove.mockImplementation(async () => { shown = { ...lecture, status: "ready" }; });
  shown = {
    ...lecture, status: "failed", title: "example.org", source_kind: "web",
    source_url: "https://example.org/gone", error_code: "web_page_gone", content_workspace_id: "w7",
  };
  render(<ReadingLibraryPage />);
  await after(200);
  const notice = screen.getByText(/example.org\/gone could not be prepared/).parentElement!;
  fireEvent.click(within(notice).getByRole("button", { name: "Remove" }));
  expect(screen.getByText("“example.org/gone” and its annotations will be deleted.")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Delete" }));
  await after(200);
  expect(mock.remove).toHaveBeenCalledWith("m1", "w7");
  expect(screen.queryByText(/could not be prepared/)).toBeNull();
});
