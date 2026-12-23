import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { PartnerComposer } from "@/components/partners/PartnerComposer";
import PasteLimitNotice from "@/components/common/PasteLimitNotice";
import {
  COMPOSER_MAX_CHARS,
  overlongPasteAsFile,
} from "@/features/chat/controllers/pending-attachments";
import * as notifications from "@/lib/notifications";
import { charactersCutByPaste } from "@/lib/paste-limit";

const field = (value: string, start = value.length, end = start) => ({
  value,
  selectionStart: start,
  selectionEnd: end,
});
const clipboard = (text: string) => ({
  clipboardData: { items: [], getData: () => text },
});

afterEach(() => vi.restoreAllMocks());

describe("a paste the input box cannot hold", () => {
  it("stays in the box while it fits, counting what it replaces", () => {
    const full = "a".repeat(COMPOSER_MAX_CHARS);
    expect(overlongPasteAsFile(field(""), full, "Pasted")).toBeNull();
    expect(overlongPasteAsFile(field(full, 0, 10), "b".repeat(10), "Pasted")).toBeNull();
  });

  it("becomes a file that holds every character", async () => {
    const chapter = "细胞膜".repeat(COMPOSER_MAX_CHARS);
    const file = overlongPasteAsFile(field("总结："), chapter, "粘贴的文字", [
      "粘贴的文字.txt",
    ]);
    expect(file?.name).toBe("粘贴的文字 2.txt");
    expect(await file?.text()).toBe(chapter);
  });

  it("is attached whole in the partner chat, and the box says so", async () => {
    const notify = vi.spyOn(notifications, "notify");
    const onSend = vi.fn(() => true);
    render(<PartnerComposer onSend={onSend} />);
    const box = screen.getByRole("textbox");
    fireEvent.paste(box, clipboard("线粒体".repeat(COMPOSER_MAX_CHARS)));
    await waitFor(() => expect(notify).toHaveBeenCalledTimes(1));
    expect(await screen.findByText(/Pasted text\.txt/)).toBeTruthy();
    expect((box as HTMLTextAreaElement).value).toBe("");
  });
});

describe("any other text box", () => {
  function pasteInto(limit: number | undefined, value: string, text: string) {
    const notify = vi.spyOn(notifications, "notify");
    render(
      <>
        <PasteLimitNotice />
        <textarea maxLength={limit} defaultValue={value} />
      </>,
    );
    fireEvent.paste(screen.getByRole("textbox"), clipboard(text));
    return notify;
  }

  it("says that text was left out, and counts it", () => {
    const cut: number[] = [];
    const count = (event: ClipboardEvent) => cut.push(charactersCutByPaste(event));
    window.addEventListener("paste", count);
    const notify = pasteInto(10, "12345", "1234567");
    window.removeEventListener("paste", count);
    expect(cut).toEqual([2]);
    expect(notify).toHaveBeenCalledWith(
      expect.stringContaining("This box is full"),
      { tone: "error" },
    );
  });

  it("says nothing when the paste fits or the box has no limit", () => {
    expect(pasteInto(10, "12345", "12345")).not.toHaveBeenCalled();
  });

  it("says nothing without a limit", () => {
    expect(pasteInto(undefined, "", "x".repeat(99))).not.toHaveBeenCalled();
  });
});
