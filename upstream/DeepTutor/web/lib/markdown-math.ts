import type { Element, ElementContent, Nodes, Parents, Root } from "hast";

/**
 * KaTeX knows these signs in a formula, but refuses them inside `\text{…}`, where
 * models write units and words: `\text{kJ·mol}^{-1}` was shown as `\cdotp`.
 */
const SIGNS: Readonly<Record<string, string>> = {
  "·": "\\cdot",
  "≠": "\\neq",
  "∉": "\\notin",
  "∑": "\\sum",
  "∏": "\\prod",
  "∫": "\\int",
};

const MACROS = Object.fromEntries(
  Object.entries(SIGNS).map(([sign, command]) => [sign, `\\TextOrMath{$${command}$}{${command}}`]),
);

/** To KaTeX a plain `%` begins a comment: the rest of the formula was dropped without a word. */
const keepPercentSigns = (latex: string) =>
  latex.replace(/(\\[\s\S])|%/g, (_match, escaped?: string) => escaped ?? "\\%");

const isOfClass = (node: Nodes, name: string): node is Element =>
  node.type === "element" &&
  Array.isArray(node.properties.className) &&
  node.properties.className.includes(name);

function keepPercentSignsIn(node: Nodes, inFormula = false): void {
  if (node.type === "text" && inFormula) node.value = keepPercentSigns(node.value);
  if (!("children" in node)) return;
  const isFormula = inFormula || isOfClass(node, "language-math");
  for (const child of node.children) keepPercentSignsIn(child, isFormula);
}

const NO_BREAK = "whitespace-nowrap";

/** Marks that may not be the last of a line. */
const OPENING_MARK = /[（［｛〔【《〈「『“‘([{]$/;

const INLINE = new Set(["a", "b", "del", "em", "i", "mark", "s", "span", "strong", "u"]);

/**
 * A browser takes every term of a drawn formula for a box, and breaks the line
 * before and after a box whatever stands beside it: a line began with the comma
 * after a formula, or ended with the bracket before one. Without breaks of its
 * own, only the places between its terms are left, and the rules for the marks
 * around it hold again.
 */
function keepMarksBeside(formula: Element, parents: readonly Parents[]): void {
  formula.properties.className = ["katex", NO_BREAK];
  const drawn = formula.children.find((child) => isOfClass(child, "katex-html"));
  if (drawn?.type === "element") {
    drawn.children = drawn.children.flatMap((term, index): ElementContent[] =>
      index > 0 && isOfClass(term, "base")
        ? [{ type: "element", tagName: "wbr", properties: {}, children: [] }, term]
        : [term],
    );
  }
  // The bracket may stand outside of the bold text that begins with the formula.
  let node: Nodes = formula;
  for (const parent of [...parents].reverse()) {
    const place = (parent.children as Nodes[]).indexOf(node);
    const before = parent.children[place - 1];
    if (before?.type === "text") {
      const mark = OPENING_MARK.exec(before.value)?.[0];
      if (!mark) return;
      before.value = before.value.slice(0, -mark.length);
      parent.children.splice(place, 0, {
        type: "element",
        tagName: "span",
        properties: { className: [NO_BREAK] },
        children: [{ type: "text", value: mark }],
      });
    }
    if (place > 0 || parent.type !== "element" || !INLINE.has(parent.tagName)) return;
    node = parent;
  }
}

function keepMarksBesideFormulas(node: Nodes, parents: readonly Parents[] = []): void {
  if (!("children" in node) || isOfClass(node, "katex-display")) return;
  if (isOfClass(node, "katex")) return keepMarksBeside(node, parents);
  for (const child of [...node.children]) keepMarksBesideFormulas(child, [...parents, node]);
}

/**
 * The plugins that draw formulas.
 *
 * `mhchem` adds `\ce{…}` and `\pu{…}` to the same KaTeX: without it a chemical
 * formula was shown as a red error. A formula that cannot be drawn, such as one
 * that is still arriving, is shown as its source in the colour of the text.
 */
export async function loadMathPlugins() {
  const [remarkMath, rehypeKatex] = await Promise.all([
    import("remark-math"),
    import("rehype-katex"),
    import("katex/contrib/mhchem"),
  ]);
  const draw = rehypeKatex.default({ errorColor: "inherit", macros: MACROS });
  return {
    remarkMath: remarkMath.default,
    rehypeKatex: () => (tree: Root, file: Parameters<typeof draw>[1]) => {
      keepPercentSignsIn(tree);
      draw(tree, file);
      keepMarksBesideFormulas(tree);
    },
  };
}
