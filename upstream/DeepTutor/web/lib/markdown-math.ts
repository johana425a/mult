/**
 * The plugins that draw formulas.
 *
 * `mhchem` adds `\ce{…}` and `\pu{…}` to the same KaTeX: without it a chemical
 * formula was shown as a red error.
 */
export async function loadMathPlugins() {
  const [remarkMath, rehypeKatex] = await Promise.all([
    import("remark-math"),
    import("rehype-katex"),
    import("katex/contrib/mhchem"),
  ]);
  return { remarkMath: remarkMath.default, rehypeKatex: rehypeKatex.default };
}
