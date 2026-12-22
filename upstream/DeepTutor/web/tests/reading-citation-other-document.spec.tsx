import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useEffect } from "react";
import { expect, it, vi } from "vitest";

const doc = (id: string) => ({
  material_id: id, title: id, filename: `${id}.txt`, render_mode: "text", unit: "section", unit_count: 9,
  unit_refs: [], outline: [], has_raw_view: false, revision: 1, notes: [], content_format: "plain",
});
const position = vi.hoisted(() => vi.fn(async () => ({ locator: 7 })));
vi.mock("@/lib/reading-api", async (original) => ({
  ...(await original<typeof import("@/lib/reading-api")>()),
  getMaterial: vi.fn(async (id: string) => doc(id)),
  listAnnotations: vi.fn(async () => []),
  getReadingPosition: position,
  saveReadingPosition: vi.fn(async () => ({})),
}));
vi.mock("@/components/reading/ReadingExtensionBar", () => ({ ReadingExtensionBar: () => null }));
vi.mock("@/components/reading/TextUnitView", () => ({
  unitLabel: () => "section",
  TextUnitView: ({ materialId, jump }: { materialId: string; jump: { locator: number } | null }) => (
    <p data-testid="view">{`${materialId} ${jump?.locator ?? "start"}`}</p>
  ),
}));

import { ReaderPane } from "@/components/reading/ReaderPane";
import { ReadingProvider, useReading } from "@/context/ReadingContext";
import { initI18n } from "@/i18n/init";

initI18n("en");

function Reader() {
  const { openMaterial } = useReading();
  useEffect(() => void openMaterial("aaaaaaaa"), [openMaterial]);
  return (
    <>
      <ReaderPane sessionId="s1" onClose={() => {}} />
      <a href="#dt-material-bbbbbbbb-locator-3">page 3 of the other document</a>
    </>
  );
}

it("opens another document at the cited page, not where it was last left", async () => {
  render(<ReadingProvider><Reader /></ReadingProvider>);
  // A document that is simply opened goes on where the reader left it.
  await waitFor(() => expect(screen.getByTestId("view")).toHaveTextContent("aaaaaaaa 7"));
  fireEvent.click(screen.getByText("page 3 of the other document"));
  await waitFor(() => expect(screen.getByTestId("view")).toHaveTextContent("bbbbbbbb 3"));
  await act(async () => void (await new Promise((resolve) => setTimeout(resolve, 50))));
  expect(screen.getByTestId("view")).toHaveTextContent("bbbbbbbb 3");
});
