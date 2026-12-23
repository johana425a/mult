/** Shapes that a clip path may hold. A group in it would clip everything away. */
const STAYS_IN = "clipPath";

/** Enough for any figure, and a drawing that multiplies itself cannot fill the page. */
const MOST_COPIED_ELEMENTS = 5000;

const NUMBER = /^[+-]?(?:\d+\.?\d*|\.\d+)(?:e[+-]?\d+)?(?:px)?$/i;

const OWN_TO_USE = new Set(["href", "xlink:href", "x", "y", "width", "height"]);

const targetOf = (use: Element) => {
  const link = (use.getAttribute("href") ?? use.getAttribute("xlink:href") ?? "").trim();
  return link.startsWith("#") ? link.slice(1) : "";
};

const isCopied = (el: Element) => el.localName.toLowerCase() === "use";

/** What a <symbol> is once it is shown: a frame of its own with the content in it. */
function frameOf(symbol: Element, use: Element): Element {
  const frame = symbol.ownerDocument.createElementNS(symbol.namespaceURI, "svg");
  for (const { name, value } of Array.from(symbol.attributes)) {
    if (name !== "xmlns") frame.setAttribute(name, value);
  }
  for (const side of ["width", "height"]) {
    const size = use.getAttribute(side);
    if (size) frame.setAttribute(side, size);
  }
  frame.append(...Array.from(symbol.childNodes));
  return frame;
}

/**
 * Puts a real copy in the place of every `<use>` of a drawing.
 *
 * A browser keeps what `<use>` shows in a tree of its own, and rules that begin at
 * the figure's frame (`.dt-svg-root .c-purple > rect`) do not reach into it. A model
 * that drew a square once in `<defs>` and then used it twenty times got twenty black
 * squares without their letters. A copy takes the colours, the text sizes and the
 * clicks like everything else in the figure.
 *
 * A `<use>` stays as it is when it points at nothing in the drawing, at itself, or
 * stands in a clip path.
 */
export function copyWhatIsUsed(root: Element): void {
  const originals = new Map<string, Element>();
  (root.cloneNode(true) as Element).querySelectorAll("[id]").forEach((el) => {
    const id = el.getAttribute("id");
    if (id && !originals.has(id)) originals.set(id, el);
  });
  let room = MOST_COPIED_ELEMENTS;

  const place = (use: Element, inside: readonly string[]) => {
    const id = targetOf(use);
    const original = originals.get(id);
    const [x, y] = ["x", "y"].map((name) => use.getAttribute(name)?.trim() || "0");
    if (!original || inside.includes(id) || use.closest(STAYS_IN)) return;
    if (!NUMBER.test(x) || !NUMBER.test(y)) return;
    room -= original.getElementsByTagName("*").length + 1;
    if (room < 0) return;

    let copy = original.cloneNode(true) as Element;
    const kind = copy.localName.toLowerCase();
    if (kind === "symbol" || kind === "svg") copy = frameOf(copy, use);
    for (const el of [copy, ...Array.from(copy.querySelectorAll("[id]"))]) {
      el.removeAttribute("id");
    }

    const group = use.ownerDocument.createElementNS(use.namespaceURI, "g");
    for (const { name, value } of Array.from(use.attributes)) {
      if (!OWN_TO_USE.has(name.toLowerCase())) group.setAttribute(name, value);
    }
    let holder = group;
    if (parseFloat(x) || parseFloat(y)) {
      holder = use.ownerDocument.createElementNS(use.namespaceURI, "g");
      holder.setAttribute("transform", `translate(${parseFloat(x)} ${parseFloat(y)})`);
      group.append(holder);
    }
    holder.append(copy);
    use.replaceWith(group);
    for (const next of [copy, ...Array.from(copy.querySelectorAll("*"))].filter(isCopied)) {
      place(next, [...inside, id]);
    }
  };

  for (const use of Array.from(root.querySelectorAll("*")).filter(isCopied)) {
    place(use, []);
  }
}
