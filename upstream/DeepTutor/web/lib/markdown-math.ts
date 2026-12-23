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
  return {
    remarkMath: remarkMath.default,
    rehypeKatex: [rehypeKatex.default, { errorColor: "inherit" }] as const,
  };
}
