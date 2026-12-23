import { expect, it } from "vitest";
import { copyWhatIsUsed } from "../../components/visualize/svg-references";

/**
 * A model draws a shape once in <defs> and then uses it. What <use> shows stands in
 * a tree of its own that the figure's colours do not reach: a figure of five enzymes
 * made of two kinds of subunits had twenty black squares and no letters in them.
 */
const drawn = (inner: string) => {
  const root = new DOMParser().parseFromString(
    `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 90 90">${inner}</svg>`,
    "image/svg+xml",
  ).documentElement;
  copyWhatIsUsed(root);
  return root;
};

it("puts a copy with its colour group in the place of a use", () => {
  const root = drawn(`<defs>
      <g id="h" class="c-purple"><rect width="9" height="9"/><text class="th">H</text></g>
    </defs>
    <use href="#h" x="25" y="-1.5"/><use href="#h" transform="scale(2)" opacity="0.5"/>`);
  expect(root.querySelector("use")).toBeNull();
  const [moved, scaled] = Array.from(root.children).slice(1);
  expect(moved.outerHTML).toContain(
    '<g transform="translate(25 -1.5)"><g class="c-purple"><rect',
  );
  expect(scaled.getAttribute("transform")).toBe("scale(2)");
  expect(scaled.getAttribute("opacity")).toBe("0.5");
  expect(scaled.firstElementChild?.getAttribute("class")).toBe("c-purple");
  // The name stays with the original alone.
  expect(root.querySelectorAll("#h")).toHaveLength(1);
  expect(root.querySelector("defs #h")).not.toBeNull();
});

it("copies what a copied part uses itself, also under the older name", () => {
  const root = drawn(`<defs>
      <rect id="cell" width="3" height="3"/>
      <g id="row"><use href="#cell"/><use href="#cell" x="4"/></g>
    </defs>
    <use xmlns:xlink="http://www.w3.org/1999/xlink" xlink:href="#row" class="c-teal"/>`);
  const row = root.children[1];
  expect(row.getAttribute("class")).toBe("c-teal");
  expect(row.querySelectorAll("rect")).toHaveLength(2);
  expect(root.querySelector("use")).toBeNull();
});

it("shows a symbol in the size that is asked for", () => {
  const root = drawn(`<symbol id="s" viewBox="0 0 10 10"><circle r="4"/></symbol>
    <use href="#s" x="5" y="6" width="20" height="30"/>`);
  const frame = root.querySelector("g > g > svg")!;
  expect(frame.getAttribute("viewBox")).toBe("0 0 10 10");
  expect([frame.getAttribute("width"), frame.getAttribute("height")]).toEqual(["20", "30"]);
  expect(frame.querySelector("circle")).not.toBeNull();
});

it("leaves alone what cannot be copied", () => {
  const root = drawn(`<rect id="r" width="5" height="5"/>
    <clipPath id="c"><use href="#r"/></clipPath>
    <use id="nowhere" href="#gone"/><use id="other" href="other.svg#r"/>
    <use id="share" href="#r" x="50%"/>`);
  expect(root.querySelectorAll("use")).toHaveLength(4);
});

it("ends with a drawing that uses itself or multiplies itself", () => {
  const circle = drawn(`<g id="a"><rect width="1" height="1"/><use href="#a"/></g>`);
  expect(circle.querySelectorAll("rect").length).toBeLessThan(5);

  const doubled = Array.from(
    { length: 30 },
    (_, i) => `<g id="n${i + 1}"><use href="#n${i}"/><use href="#n${i}"/></g>`,
  ).join("");
  const root = drawn(`<defs><rect id="n0" width="1" height="1"/>${doubled}</defs><use href="#n30"/>`);
  expect(root.getElementsByTagName("*").length).toBeLessThan(20_000);
});
