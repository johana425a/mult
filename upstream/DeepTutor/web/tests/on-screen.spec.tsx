import { act, fireEvent, render, screen } from "@testing-library/react";
import { useRef } from "react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { useOnScreen } from "@/hooks/useOnScreen";

/** Top edge of the card in the window; the scrolling area covers 100 to 500. */
let top = 0;
let resized: () => void = () => {};

beforeEach(() => {
  vi.stubGlobal("ResizeObserver", class {
    constructor(notify: () => void) { resized = notify; }
    observe() {}
    disconnect() {}
  });
  vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
    return this.id === "card" ? new DOMRect(0, top, 600, 200) : new DOMRect(0, 100, 600, 400);
  });
});
afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks(); });

const findCard = () => document.getElementById("card");
function Page({ card = true }: { card?: boolean }) {
  const root = useRef<HTMLDivElement>(null);
  const visible = useOnScreen(root, findCard);
  return <div ref={root} data-testid="root">{card && <div id="card" />}<output>{String(visible)}</output></div>;
}

it("follows the card through scrolling, resizing and being drawn or removed", () => {
  top = 520;
  const { rerender } = render(<Page />);
  const answer = () => screen.getByRole("status").textContent;
  expect(answer()).toBe("false");
  top = 480;
  fireEvent.scroll(screen.getByTestId("root"));
  expect(answer()).toBe("true");
  top = -120;
  act(() => resized());
  expect(answer()).toBe("false");
  top = 200;
  rerender(<Page />);
  expect(answer()).toBe("true");
  rerender(<Page card={false} />);
  expect(answer()).toBe("false");
});
