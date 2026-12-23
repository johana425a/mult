import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { PartnerComposer } from "@/components/partners/PartnerComposer";
import { initI18n } from "@/i18n/init";

initI18n("en");

/** Files whose reading fails, as with a file that is gone or locked. */
const unreadable = new Set<string>();
/** Files whose reading waits for the test, as with a file in the cloud. */
const waiting = new Map<string, () => void>();

beforeEach(() => {
  const read = FileReader.prototype.readAsDataURL;
  vi.spyOn(FileReader.prototype, "readAsDataURL").mockImplementation(
    function (this: FileReader, blob: Blob) {
      const { name } = blob as File;
      if (unreadable.has(name)) {
        queueMicrotask(() => this.dispatchEvent(new ProgressEvent("error")));
      } else if (waiting.has(name)) {
        waiting.set(name, () => read.call(this, blob));
      } else {
        read.call(this, blob);
      }
    },
  );
});

afterEach(() => {
  unreadable.clear();
  waiting.clear();
  vi.restoreAllMocks();
});

const text = (name: string) => new File([name], name, { type: "text/plain" });

function openBox() {
  const onSend = vi.fn((_content: string, _files: { filename: string }[]) => true);
  const { container } = render(<PartnerComposer onSend={onSend} />);
  const input = container.querySelector<HTMLInputElement>("input[type=file]");
  return {
    onSend,
    add: (files: File[]) => fireEvent.change(input!, { target: { files } }),
    sentFiles: () => onSend.mock.calls.map(([, files]) => files.map((file) => file.filename)),
    send: (question: string) => {
      const box = screen.getByRole("textbox");
      fireEvent.change(box, { target: { value: question } });
      fireEvent.keyDown(box, { key: "Enter" });
    },
  };
}

it("attaches the readable files and names the one it could not read", async () => {
  unreadable.add("moved.pdf");
  const box = openBox();
  box.add([
    text("notes.txt"),
    new File(["x"], "moved.pdf", { type: "application/pdf" }),
    text("terms.txt"),
  ]);
  expect((await screen.findByRole("alert")).textContent).toMatch(/^moved\.pdf could not be read/);
  box.send("What do they say?");
  expect(box.sentFiles()).toEqual([["notes.txt", "terms.txt"]]);
});

it("names every file it did not take", async () => {
  unreadable.add("moved.txt");
  const box = openBox();
  box.add(["a.exe", "b.exe", "moved.txt", "notes.txt"].map(text).map(
    (file) => file.name.endsWith(".exe") ? new File(["x"], file.name, { type: "application/x-msdownload" }) : file,
  ));
  await waitFor(() => expect(screen.getByRole("alert").textContent).toContain("moved.txt could not be read"));
  expect(screen.getByRole("alert").textContent).toContain("Unsupported file type: a.exe, b.exe");
});

it("holds the question until the file has been read", async () => {
  waiting.set("cloud.txt", () => {});
  const box = openBox();
  box.add([text("cloud.txt")]);
  box.send("What is in it?");
  expect(box.onSend).not.toHaveBeenCalled();
  expect((await screen.findByRole("status")).textContent).toMatch(/^Reading the added files/);
  expect((screen.getByRole("textbox") as HTMLTextAreaElement).value).toBe("What is in it?");

  act(() => waiting.get("cloud.txt")!());
  await waitFor(() => expect(screen.queryByRole("status")).toBeNull());
  box.send("What is in it?");
  expect(box.sentFiles()).toEqual([["cloud.txt"]]);
});
