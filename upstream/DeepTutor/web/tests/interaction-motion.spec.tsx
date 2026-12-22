import { act, render } from "@testing-library/react";
import { readFileSync } from "node:fs";
import { useRef } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { appView } from "@/components/layout/app-view";
import { chevronTurn, startInteractionMotion } from "@/shared/ui/interaction-motion";
import { useViewFade } from "@/shared/ui/useViewFade";

/** jsdom has no Web Animations API, so the calls are recorded instead. */
type Played = { element: Element; frames: Keyframe[] };
let played: Played[] = [];
let stop = () => {};
let reduced = false;

const flush = () => act(async () => {});
const press = () => document.body.dispatchEvent(new Event("pointerdown", { bubbles: true }));
const leaving = () => document.querySelectorAll("[data-anim-leaving]");
const playedOn = (id: string) => played.filter(({ element }) => element.getAttribute("data-testid") === id);

beforeEach(() => {
  played = [];
  reduced = false;
  vi.useFakeTimers();
  HTMLElement.prototype.animate = SVGElement.prototype.animate = function (this: Element, frames) {
    played.push({ element: this, frames: frames as Keyframe[] });
    return {} as Animation;
  };
  vi.stubGlobal("matchMedia", () => ({ get matches() { return reduced; } }));
  stop = startInteractionMotion();
});

afterEach(() => {
  stop();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  delete (HTMLElement.prototype as Partial<HTMLElement>).animate;
  delete (SVGElement.prototype as Partial<SVGElement>).animate;
});

function Panel({ open, kind = "fold" }: { open: boolean; kind?: string }) {
  return (
    <section>
      {open && (
        <div data-anim={kind} data-testid="panel" id="panel" role="menu">
          <input type="radio" name="choice" />
        </div>
      )}
      <p>after</p>
    </section>
  );
}

describe("interaction motion", () => {
  it("stays still until the first press, and when a page mounts already open", async () => {
    const view = render(<Panel open={false} />);
    view.rerender(<Panel open />);
    await flush();
    expect(played).toHaveLength(0);

    press();
    render(<Panel open />);
    await flush();
    expect(played).toHaveLength(0);
  });

  it("plays an entry, then keeps a closed element inert in place until its exit ends", async () => {
    press();
    const view = render(<Panel open={false} />);
    view.rerender(<Panel open />);
    await flush();
    expect(playedOn("panel")).toHaveLength(1);

    view.rerender(<Panel open={false} />);
    await flush();
    const ghost = leaving()[0] as HTMLElement;
    expect(ghost.nextElementSibling?.textContent).toBe("after");
    expect(ghost.inert).toBe(true);
    // It must not answer for the live element, nor steal its radio group.
    expect(document.getElementById("panel")).toBeNull();
    expect(view.queryByRole("menu")).toBeNull();
    expect(ghost.querySelector("[name]")).toBeNull();

    vi.advanceTimersByTime(300);
    await flush();
    expect(leaving()).toHaveLength(0);
  });

  it("lets React open the element again while the old one is still closing", async () => {
    press();
    const view = render(<Panel open />);
    view.rerender(<Panel open={false} />);
    await flush();
    view.rerender(<Panel open />);
    await flush();
    expect(leaving()).toHaveLength(0);
    expect(view.getAllByTestId("panel")).toHaveLength(1);
    view.unmount();
    expect(document.querySelector("[data-anim]")).toBeNull();
  });

  it("does not animate a list that reloads, or an element that only moved", async () => {
    press();
    const List = ({ rows }: { rows: string[] }) => (
      <ul>{rows.map((row) => <li key={row} data-anim="fold">{row}</li>)}</ul>
    );
    const view = render(<List rows={["a", "b"]} />);
    view.rerender(<List rows={["b", "a"]} />);
    await flush();
    expect(played).toHaveLength(0);
    view.rerender(<List rows={["1", "2", "3", "4", "5"]} />);
    await flush();
    expect(played).toHaveLength(0);
    expect(leaving()).toHaveLength(0);
    view.rerender(<List rows={["1", "2", "4", "5"]} />);
    await flush();
    expect(leaving()).toHaveLength(1);
  });

  it("closes a deleted row even when the list refills itself at the end", async () => {
    press();
    const List = ({ rows }: { rows: string[] }) => (
      <ul>{rows.map((row) => <li key={row} data-anim="fold" data-testid={row}>{row}</li>)}</ul>
    );
    const view = render(<List rows={["a", "b", "c"]} />);
    view.rerender(<List rows={["b", "c", "d"]} />);
    await flush();
    expect(leaving()[0]?.textContent).toBe("a");
    expect(leaving()[0]?.nextElementSibling?.textContent).toBe("b");
    expect(playedOn("d")).toHaveLength(1);
  });

  it("brings in the rows of 'show more' one after another without moving them", async () => {
    press();
    const List = ({ count }: { count: number }) => (
      <ul>{Array.from({ length: count }, (_, row) => <li key={row} data-anim="fold">{row}</li>)}</ul>
    );
    const view = render(<List count={5} />);
    view.rerender(<List count={10} />);
    await flush();
    expect(played).toHaveLength(5);
    expect(played.every(({ frames }) => !("height" in frames[0]))).toBe(true);
    view.rerender(<List count={60} />);
    await flush();
    expect(played).toHaveLength(5);
  });

  it("holds a dialog's window-wide blur back until it has arrived", async () => {
    press();
    const view = render(<Panel open={false} kind="overlay" />);
    view.rerender(<Panel open kind="overlay" />);
    await flush();
    expect(view.getByTestId("panel").hasAttribute("data-anim-moving")).toBe(true);
    vi.advanceTimersByTime(300);
    expect(view.getByTestId("panel").hasAttribute("data-anim-moving")).toBe(false);
  });

  it("glides rows to their new places when their order changes", async () => {
    const List = ({ order }: { order: string[] }) => (
      <ul data-reorder="">
        {order.map((id) => (
          <li key={id} data-testid={id} />
        ))}
      </ul>
    );
    // jsdom has no layout, so each row is 40px tall by its position.
    vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
      const index = this.parentElement?.matches("[data-reorder]") ? [...this.parentElement.children].indexOf(this) : 0;
      return { top: index * 40 } as DOMRect;
    });
    const view = render(<List order={["a", "b", "c"]} />);
    press();
    document.body.click();
    view.rerender(<List order={["b", "a", "c"]} />);
    await flush();
    vi.restoreAllMocks();
    expect(playedOn("a")[0].frames[0]).toEqual({ translate: "0 -40px" });
    expect(playedOn("b")[0].frames[0]).toEqual({ translate: "0 40px" });
    expect(playedOn("c")).toHaveLength(0);
  });

  it("turns a card's other face into view without keeping the old one", async () => {
    press();
    const Card = ({ side }: { side: string }) => (
      <button type="button">
        <span key={side} data-anim="flip" data-testid={side} />
      </button>
    );
    const view = render(<Card side="front" />);
    view.rerender(<Card side="back" />);
    await flush();
    expect(playedOn("back")).toHaveLength(1);
    expect(leaving()).toHaveLength(0);
  });

  it("removes and inserts at once under reduced motion", async () => {
    reduced = true;
    press();
    const view = render(<Panel open />);
    view.rerender(<Panel open={false} />);
    await flush();
    expect(leaving()).toHaveLength(0);
    expect(played).toHaveLength(0);
  });

  it("never animates height inside the chat transcript (ADR-0004)", async () => {
    press();
    const Message = ({ open }: { open: boolean }) => (
      <div data-chat-message-role="assistant"><Panel open={open} /></div>
    );
    const view = render(<Message open={false} />);
    view.rerender(<Message open />);
    await flush();
    expect(playedOn("panel")[0].frames).toEqual([{ opacity: 0 }, { opacity: 1 }]);
    view.rerender(<Message open={false} />);
    await flush();
    expect(leaving()).toHaveLength(0);
  });

  it("turns a chevron from its old direction and pops other icons in controls", async () => {
    press();
    const Toggle = ({ on, icon }: { on: boolean; icon: string }) => (
      <button>
        {on ? <svg key="on" className={`lucide lucide-${icon}-down`} /> : <svg key="off" className={`lucide lucide-${icon}-right`} />}
      </button>
    );
    const view = render(<Toggle on={false} icon="chevron" />);
    view.rerender(<Toggle on icon="chevron" />);
    await flush();
    expect(played[0].frames[0]).toEqual({ rotate: "-90deg" });
    const icon = (name: string) => {
      const element = document.createElement("i");
      element.className = `lucide-chevron-${name}`;
      return element;
    };
    expect(chevronTurn(icon("up"), icon("right"))).toBe(-90);
    expect(chevronTurn(icon("up"), document.createElement("i"))).toBeNull();
  });

  it("fades a container only when its view changes", () => {
    const View = ({ name }: { name: string }) => {
      const ref = useRef<HTMLDivElement>(null);
      useViewFade(ref, name);
      return <div ref={ref}>{name}</div>;
    };
    const view = render(<View name="one" />);
    view.rerender(<View name="one" />);
    expect(played).toHaveLength(0);
    view.rerender(<View name="two" />);
    expect(played).toHaveLength(1);
  });

  it("treats an address that only gains an id as the same page", () => {
    expect(appView("/chat/abc")).toBe(appView("/chat"));
    expect(appView("/learning/mastery/p1/sessions/s1")).toBe(appView("/learning/mastery/p1/sessions"));
    expect(appView("/notebooks/n1")).toBe(appView("/notebooks"));
    expect(appView("/space/skills")).not.toBe(appView("/space"));
    expect(appView(null)).toBe("");
  });

  it("keeps the edge of a pressed control pressable", () => {
    const css = readFileSync("app/interaction-motion.css", "utf8");
    const guard = /@media \(prefers-reduced-motion: no-preference\) \{[^{]*\{([^}]*)\}/.exec(css);
    expect(guard?.[0]).toContain(":not(:has(:is(a, button, input, [role=\"button\"]):active))");
    expect(guard?.[1]).toMatch(/position: absolute;\s*z-index: -1;\s*inset: -8px;/);
  });
});
