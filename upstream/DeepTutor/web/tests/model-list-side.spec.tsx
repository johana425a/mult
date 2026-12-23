import { afterEach, describe, expect, it, vi } from "vitest";
import { opensFromTheLeft } from "@/components/chat/home/ModelSelector";

function rect(left: number, right: number) {
  return { left, right, top: 0, bottom: 40, width: right - left, height: 40, x: left, y: 0 } as DOMRect;
}

/** A button from `left` to `right` in a page that starts at 221 and cuts what leaves it. */
function buttonAt(left: number, right: number) {
  const page = document.createElement("main");
  page.style.overflowX = "hidden";
  const button = document.createElement("button");
  page.append(button);
  document.body.append(page);
  vi.spyOn(page, "getBoundingClientRect").mockReturnValue(rect(221, 1024));
  vi.spyOn(button, "getBoundingClientRect").mockReturnValue(rect(left, right));
  return button;
}

describe("the side to which the list of models opens", () => {
  afterEach(() => {
    document.body.replaceChildren();
    vi.restoreAllMocks();
  });

  it("starts at the button when the page would cut its names off", () => {
    expect(opensFromTheLeft(buttonAt(240, 410))).toBe(true);
  });

  it("ends at the button where there is room", () => {
    expect(opensFromTheLeft(buttonAt(800, 1000))).toBe(false);
  });
});
