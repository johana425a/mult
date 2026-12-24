import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";

import { FileDropArea } from "@/components/common/FileDropArea";
import { PartnerComposer } from "@/components/partners/PartnerComposer";
import { initI18n } from "@/i18n/init";

/**
 * Files used to be taken only by the message box: one that was dropped on the
 * answers above it was lost without a word.
 */
initI18n("en");

const pdf = () => new File(["%PDF"], "chapter 3.pdf", { type: "application/pdf" });
const fromFolder = (files: File[]) => ({ dataTransfer: { types: ["Files"], files } });
// What Chromium hands over for a picture that is dragged inside a page.
const fromPage = (files: File[]) => ({
  dataTransfer: { types: ["text/plain", "text/uri-list", "text/html", "Files"], files },
});

function open() {
  const page = vi.fn();
  render(
    <div onDrop={(event) => page(event.defaultPrevented)}>
      <FileDropArea>
        <p>The answer</p>
        <PartnerComposer onSend={() => true} />
      </FileDropArea>
    </div>,
  );
  return { answer: screen.getByText("The answer"), box: screen.getByRole("textbox"), page };
}

it("takes a file that is dropped on the answers", async () => {
  const { answer } = open();
  expect(fireEvent.dragOver(answer, fromFolder([]))).toBe(false);
  expect(screen.getByText("Drop files here")).toBeTruthy();
  fireEvent.drop(answer, fromFolder([pdf()]));
  expect(await screen.findAllByText("chapter 3.pdf")).toHaveLength(1);
  expect(screen.queryByText("Drop files here")).toBeNull();
});

it("takes a file that is dropped on the box only once", async () => {
  const { answer, box } = open();
  fireEvent.dragOver(answer, fromFolder([]));
  fireEvent.dragOver(box, fromFolder([]));
  fireEvent.drop(box, fromFolder([pdf()]));
  expect(await screen.findAllByText("chapter 3.pdf")).toHaveLength(1);
  expect(screen.queryByText("Drop files here")).toBeNull();
});

it("does not add a picture of an answer that is moved by a slip of the mouse", async () => {
  const { answer, box, page } = open();
  const picture = () => new File(["x"], "figure.png", { type: "image/png" });
  expect(fireEvent.dragOver(answer, fromPage([]))).toBe(true);
  fireEvent.drop(answer, fromPage([picture()]));
  expect(page).toHaveBeenLastCalledWith(false);
  expect(screen.queryByAltText("figure.png")).toBeNull();
  // Brought to the box, it is meant.
  fireEvent.drop(box, fromPage([picture()]));
  expect(await screen.findAllByAltText("figure.png")).toHaveLength(1);
});

it("leaves text that is dragged into the box to the browser", () => {
  const { box, page } = open();
  const words = { dataTransfer: { types: ["text/plain", "text/html"], files: [] } };
  expect(fireEvent.dragOver(box, words)).toBe(true);
  expect(screen.queryByText("Drop files here")).toBeNull();
  fireEvent.drop(box, words);
  expect(page).toHaveBeenLastCalledWith(false);
});
