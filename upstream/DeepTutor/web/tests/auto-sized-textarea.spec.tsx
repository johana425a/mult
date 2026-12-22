import { act, render, screen } from "@testing-library/react";
import { useRef } from "react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { useAutoSizedTextarea } from "@/lib/use-auto-sized-textarea";

let width = 0;
let resized: () => void = () => {};

beforeEach(() => {
  vi.stubGlobal(
    "ResizeObserver",
    class {
      constructor(callback: () => void) {
        resized = callback;
      }
      observe() {}
      disconnect() {}
    },
  );
  // Text in a narrow box wraps: the narrower the box, the taller the content.
  vi.spyOn(HTMLTextAreaElement.prototype, "clientWidth", "get").mockImplementation(() => width);
  vi.spyOn(HTMLTextAreaElement.prototype, "scrollHeight", "get").mockImplementation(() =>
    width < 100 ? 520 : 28,
  );
});

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

function Box() {
  const ref = useRef<HTMLTextAreaElement | null>(null);
  useAutoSizedTextarea(ref, "", { min: 28, max: 200 });
  return <textarea ref={ref} aria-label="box" />;
}

it("fits again when a panel that was still opening gets its real width", () => {
  width = 10;
  render(<Box />);
  const box = screen.getByLabelText("box");
  expect(box.style.height).toBe("200px");

  width = 320;
  act(() => resized());
  expect(box.style.height).toBe("28px");
  expect(box.style.overflowY).toBe("hidden");
});
