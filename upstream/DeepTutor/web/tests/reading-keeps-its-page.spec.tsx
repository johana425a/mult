import { act, render, screen, waitFor } from "@testing-library/react";
import { useEffect } from "react";
import { beforeEach, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({ stored: 7, saved: [] as number[], report: (_locator: number) => {} }));
vi.mock("@/lib/reading-api", async (original) => ({
  ...(await original<typeof import("@/lib/reading-api")>()),
  getMaterial: vi.fn(async (id: string) => ({
    material_id: id, title: id, filename: `${id}.txt`, render_mode: "text", unit: "section", unit_count: 9,
    unit_refs: [], outline: [], has_raw_view: false, revision: 1, notes: [], content_format: "plain",
  })),
  listAnnotations: vi.fn(async () => []),
  getReadingPosition: vi.fn(async () => ({ locator: api.stored })),
  saveReadingPosition: vi.fn(async (_id: string, place: { locator: number }) => void api.saved.push(place.locator)),
}));
vi.mock("@/components/reading/ReadingExtensionBar", () => ({ ReadingExtensionBar: () => null }));
// Like the real views: page 1 is on screen, and reported, until the jump is carried out.
vi.mock("@/components/reading/TextUnitView", () => ({
  unitLabel: () => "section",
  TextUnitView: ({ jump, onVisibleLocatorChange }: { jump: { locator: number } | null; onVisibleLocatorChange?: (locator: number) => void }) => {
    api.report = (locator) => onVisibleLocatorChange?.(locator);
    useEffect(() => void onVisibleLocatorChange?.(1), [onVisibleLocatorChange]);
    return <p data-testid="view">{jump?.locator ?? "start"}</p>;
  },
}));

import { ReaderPane } from "@/components/reading/ReaderPane";
import { ReadingProvider, useReading } from "@/context/ReadingContext";
import { initI18n } from "@/i18n/init";

initI18n("en");

function Reader({ session }: { session: string | null }) {
  const { openMaterial } = useReading();
  useEffect(() => void openMaterial("aaaaaaaa"), [openMaterial]);
  return <ReaderPane sessionId={session} onClose={() => {}} />;
}
const page = (session: string | null) => <ReadingProvider><Reader session={session} /></ReadingProvider>;
// A place is written 400 ms after the last move.
const saved = () => act(async () => void (await new Promise((done) => setTimeout(done, 450))));

beforeEach(() => { api.saved = []; api.stored = 7; });

it("goes on at the stored page when the conversation is known only afterwards", async () => {
  const { rerender } = render(page(null));
  await waitFor(() => expect(screen.getByTestId("view")).toHaveTextContent("7"));
  rerender(page("s1"));
  await saved();
  expect(screen.getByTestId("view")).toHaveTextContent("7");
  // The document was still being drawn: page 1 did not replace the stored page.
  expect(api.saved).toEqual([]);

  act(() => api.report(7));
  await saved();
  act(() => api.report(1));
  await saved();
  expect(api.saved).toEqual([7, 1]);
});

it("remembers a document that is opened for the first time", async () => {
  api.stored = 1;
  render(page("s1"));
  await screen.findByTestId("view");
  await saved();
  expect(api.saved).toEqual([1]);
  expect(screen.getByTestId("view")).toHaveTextContent("start");
});
