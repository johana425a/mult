import { readFileSync } from "node:fs";
import path from "node:path";
import { afterEach, beforeEach, expect, it } from "vitest";

/**
 * The colour groups of a drawing (c-teal, c-coral, …).
 *
 * The rules told the model that a group colours the shapes in it, and it put the
 * two curves of an energy diagram into such groups. Curves got no stroke there,
 * so the figure had its labels and no curves.
 */
const css = readFileSync(
  path.resolve(__dirname, "../../components/visualize/svg-theme.css"),
  "utf-8",
);

const figure = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 90 90">
  <g class="c-teal">
    <path id="curve" d="M1 1C2 9 5 9 9 1"/>
    <path id="area" d="M1 1L9 1L9 9Z"/>
    <line id="line" x1="1" y1="1" x2="9" y2="1"/>
    <path id="named" d="M1 1H9" stroke="rgb(9, 9, 9)"/>
    <path id="arrow" class="arr" d="M1 1H9"/>
    <path id="own" class="own" d="M1 1H9"/>
    <rect id="shape" width="9" height="9"/>
    <rect id="frame" width="9" height="9" fill="none"/>
    <g transform="translate(1 1)"><rect id="moved" width="9" height="9"/></g>
  </g>
  <text id="bare">v</text>
  <g fill="none"><text id="unpainted">v</text></g>
  <g fill="rgb(7, 7, 7)"><text id="painted">v</text></g>
  <g class="ts">
    <text id="tick">0.10</text>
    <text id="heading" class="th">v</text>
    <g class="c-teal"><text id="coloured">0.02</text></g>
    <text id="red" fill="rgb(8, 8, 8)">0.04</text>
  </g>
</svg>`;

const look = (id: string) => {
  const style = getComputedStyle(document.getElementById(id)!);
  return [style.getPropertyValue("fill"), style.getPropertyValue("stroke")];
};

beforeEach(() => {
  // The second one stands for the <style> that a drawing may bring itself.
  document.head.innerHTML = `<style>${css}</style>
    <style>.own { fill: rgb(4, 5, 6); stroke: rgb(1, 2, 3); }</style>`;
  document.body.innerHTML = `<div class="dt-svg-root">${figure}</div>`;
});
afterEach(() => {
  document.head.innerHTML = "";
  document.body.innerHTML = "";
});

it("draws the curves and lines of a colour group in its colour", () => {
  expect(look("curve")).toEqual(["var(--line-fill)", "var(--stroke)"]);
  expect(look("line")[1]).toBe("var(--stroke)");
  expect(css).toMatch(/--line-fill: none;/);
});

it("fills a closed path and a shape in a nested group", () => {
  for (const id of ["area", "shape", "moved"]) {
    expect(look(id)).toEqual(["var(--fill)", "var(--stroke)"]);
  }
});

it("gives a text the colour of the theme, also when its role stands on the group", () => {
  const colour = (id: string) => look(id)[0];
  // They were black, on a dark theme too: the numbers on the axes of a chart.
  expect(colour("tick")).toBe("var(--muted-foreground)");
  expect(getComputedStyle(document.getElementById("tick")!.parentElement!).fontSize).toBe("12px");
  for (const id of ["bare", "unpainted", "heading"]) {
    expect(colour(id)).toBe("var(--foreground)");
  }
  expect(colour("coloured")).toBe("var(--text)");
  // An attribute has no weight in CSS, so the rules must not reach these two.
  for (const id of ["painted", "red"]) expect(colour(id)).not.toMatch(/var\(/);
});

it("leaves what the drawing says itself", () => {
  expect(look("named")[1]).not.toBe("var(--stroke)");
  expect(look("arrow")[1]).toBe("var(--muted-foreground)");
  expect(look("own")).toEqual(["rgb(4, 5, 6)", "rgb(1, 2, 3)"]);
  for (const id of ["arrow", "frame"]) {
    expect(look(id)[0]).not.toMatch(/var\(/);
  }
});
