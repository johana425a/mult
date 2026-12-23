import type { Nodes, Root } from "hast";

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

function keepPercentSignsIn(node: Nodes, inFormula = false): void {
  if (node.type === "text" && inFormula) node.value = keepPercentSigns(node.value);
  if (!("children" in node)) return;
  const classes = node.type === "element" ? node.properties.className : undefined;
  const isFormula = inFormula || (Array.isArray(classes) && classes.includes("language-math"));
  for (const child of node.children) keepPercentSignsIn(child, isFormula);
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
    },
  };
}
