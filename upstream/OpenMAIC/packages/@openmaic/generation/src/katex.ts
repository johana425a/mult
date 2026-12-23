/**
 * KaTeX as the lessons use it. Draw formulas with this, not with the package:
 *
 * - it knows the chemistry commands `\ce` and `\pu`, without which a reaction
 *   such as `\ce{H2O2 -> H2O + O2}` is drawn as a red error;
 * - it takes the signs that KaTeX refuses inside `\text{…}`, where models write
 *   units and words, such as the dot of `\text{kJ·mol}^{-1}`;
 * - a plain `%` is a percent sign. KaTeX begins a comment there and drops the
 *   rest of the formula without a word.
 */
import katex, { type KatexOptions } from 'katex';
import 'katex/contrib/mhchem';

const SIGNS: Readonly<Record<string, string>> = {
  '·': '\\cdot',
  '≠': '\\neq',
  '∉': '\\notin',
  '∑': '\\sum',
  '∏': '\\prod',
  '∫': '\\int',
};

export const FORMULA_MACROS: Readonly<Record<string, string>> = Object.fromEntries(
  Object.entries(SIGNS).map(([sign, command]) => [sign, `\\TextOrMath{$${command}$}{${command}}`]),
);

const keepPercentSigns = (latex: string) =>
  latex.replace(/(\\[\s\S])|%/g, (_match, escaped?: string) => escaped ?? '\\%');

function renderToString(latex: string, options?: KatexOptions): string {
  return katex.renderToString(keepPercentSigns(latex), {
    ...options,
    macros: { ...FORMULA_MACROS, ...options?.macros },
  });
}

const lessonKatex = { renderToString };
export default lessonKatex;
