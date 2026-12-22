import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { Disclosure } from "@/shared/ui/Disclosure";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function animate(name: string) {
  const original = window.getComputedStyle.bind(window);
  vi.spyOn(window, "getComputedStyle").mockImplementation((element, pseudo) =>
    Object.assign(original(element, pseudo), { animationName: name }),
  );
}

/** jsdom has no AnimationEvent, so React listens for the prefixed name there. */
function endAnimation(element: Element) {
  fireEvent.animationEnd(element);
  fireEvent(element, new Event("webkitAnimationEnd", { bubbles: true }));
}

it("draws an initially open section without motion", () => {
  render(<Disclosure open>Rows</Disclosure>);
  expect(screen.getByText("Rows").parentElement).not.toHaveAttribute("data-motion");
});

it("keeps closing content inert until its own fold ends, then removes it", () => {
  animate("ds-fold");
  const view = render(<Disclosure open><i>Rows</i></Disclosure>);
  view.rerender(<Disclosure open={false}><i>Rows</i></Disclosure>);
  const section = view.container.firstElementChild!;
  expect(section).toHaveAttribute("data-motion", "close");
  expect(section).toHaveAttribute("inert");
  endAnimation(screen.getByText("Rows"));
  expect(screen.getByText("Rows")).toBeInTheDocument();
  endAnimation(section);
  expect(screen.queryByText("Rows")).toBeNull();
});

it("folds at once where no animation runs", () => {
  const view = render(<Disclosure open>Rows</Disclosure>);
  view.rerender(<Disclosure open={false}>Rows</Disclosure>);
  expect(screen.queryByText("Rows")).toBeNull();
});
