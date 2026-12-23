import { readFileSync } from "node:fs";
import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";

import ImeKeyGuard from "@/components/common/ImeKeyGuard";

it("leaves the keys of an input method to the input method", () => {
  const onKeyDown = vi.fn();
  const onEscape = vi.fn();
  window.addEventListener("keydown", onEscape);
  render(
    <>
      <ImeKeyGuard />
      <input aria-label="name" onKeyDown={onKeyDown} />
      <div aria-label="editor" role="textbox" tabIndex={0} onKeyDown={onKeyDown} />
    </>,
  );
  const field = screen.getByLabelText("name");
  // Chrome marks the event; Safari sends it after the composition, as 229.
  for (const key of [{ isComposing: true }, { keyCode: 229 }]) {
    fireEvent.keyDown(field, { key: "Enter", ...key });
    fireEvent.keyDown(field, { key: "Escape", ...key });
  }
  expect(onKeyDown).not.toHaveBeenCalled();
  expect(onEscape).not.toHaveBeenCalled();

  fireEvent.keyDown(field, { key: "Enter", keyCode: 13 });
  expect(onKeyDown).toHaveBeenCalledOnce();
  // A rich editor follows the composition itself.
  fireEvent.keyDown(screen.getByLabelText("editor"), {
    key: "Enter",
    isComposing: true,
  });
  expect(onKeyDown).toHaveBeenCalledTimes(2);
  window.removeEventListener("keydown", onEscape);
});

it("is on every page", () => {
  expect(readFileSync("app/layout.tsx", "utf8")).toContain("<ImeKeyGuard />");
});
