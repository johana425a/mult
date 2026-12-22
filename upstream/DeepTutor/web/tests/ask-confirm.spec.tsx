import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

import ConfirmHost from "@/components/common/ConfirmHost";
import { Dialog } from "@/shared/ui/Dialog";
import { initI18n } from "@/i18n/init";
import { askConfirm, splitQuestion } from "@/lib/ask-confirm";

initI18n("en");
afterEach(() => vi.restoreAllMocks());

const CHAT = "Permanently delete this chat and its tutor threads? This cannot be undone.";

/** Asks, and says whether an answer has come. */
async function ask(message: string, action?: string) {
  const answered = vi.fn();
  await act(async () => void askConfirm(message, action).then(answered));
  return answered;
}
const press = (name: string) => act(async () => void fireEvent.click(screen.getByRole("button", { name })));
const key = (name: string, options = {}) =>
  act(async () => void fireEvent.keyDown(document.activeElement!, { key: name, ...options }));

it("asks in a window of the app and answers yes only to its button", async () => {
  const system = vi.spyOn(window, "confirm");
  render(<ConfirmHost />);
  const answered = await ask(CHAT);
  const dialog = screen.getByRole("alertdialog", {
    name: "Permanently delete this chat and its tutor threads?",
  });
  expect(dialog).toHaveTextContent("This cannot be undone.");
  expect(answered).not.toHaveBeenCalled();
  await press("Delete");
  expect(answered).toHaveBeenCalledExactlyOnceWith(true);
  expect(screen.queryByRole("alertdialog")).toBeNull();
  expect(system).not.toHaveBeenCalled();
});

it("starts on the harmless button, keeps the keyboard inside and gives it back", async () => {
  render(<><button>Remove</button><input aria-label="message" /><ConfirmHost /></>);
  screen.getByRole("button", { name: "Remove" }).focus();
  const answered = await ask("Delete this entry?");
  const cancel = screen.getByRole("button", { name: "Cancel" });
  const close = screen.getByRole("button", { name: "Close" });
  const yes = screen.getByRole("button", { name: "Delete" });
  expect(cancel).toHaveFocus();
  yes.focus();
  await key("Tab");
  expect(close).toHaveFocus();
  await key("Tab", { shiftKey: true });
  expect(yes).toHaveFocus();
  await press("Cancel");
  expect(answered).toHaveBeenCalledExactlyOnceWith(false);
  expect(screen.getByRole("button", { name: "Remove" })).toHaveFocus();
});

it("closes alone on Escape, over a dialog that stays open", async () => {
  const closed = vi.fn();
  render(
    <>
      <Dialog open onClose={closed} title="Tags">list</Dialog>
      <ConfirmHost />
    </>,
  );
  const answered = await ask("Delete this tag?");
  await key("Escape");
  expect(answered).toHaveBeenCalledExactlyOnceWith(false);
  expect(closed).not.toHaveBeenCalled();
  expect(screen.queryByRole("alertdialog")).toBeNull();
});

it("shows two questions one after the other", async () => {
  render(<ConfirmHost />);
  const first = await ask("Uninstall this?", "Uninstall");
  const second = await ask("Delete this?");
  await press("Uninstall");
  expect(first).toHaveBeenCalledExactlyOnceWith(true);
  expect(second).not.toHaveBeenCalled();
  await press("Cancel");
  expect(second).toHaveBeenCalledExactlyOnceWith(false);
});

it("still asks when its window is not there", async () => {
  const system = vi.spyOn(window, "confirm").mockReturnValue(false);
  await expect(askConfirm(CHAT)).resolves.toBe(false);
  expect(system).toHaveBeenCalledExactlyOnceWith(CHAT);
});

it.each([
  ["永久删除此聊天及其导师线程？此操作无法撤销。", "永久删除此聊天及其导师线程？", "此操作无法撤销。"],
  ["删除标签？\n\n使用中的工作区：甲", "删除标签？", "使用中的工作区：甲"],
  ["No question mark", "No question mark", ""],
])("splits %j into the question and what follows", (message, title, detail) => {
  expect(splitQuestion(message)).toEqual({ title, detail });
});
