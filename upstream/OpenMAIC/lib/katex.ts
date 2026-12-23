/**
 * KaTeX as the classroom uses it: with the chemistry commands `\ce` and `\pu`.
 *
 * Without the extension a reaction such as `\ce{H2O2 -> H2O + O2}` is drawn as
 * a red error on the page. Import KaTeX from here, not from the package.
 */
import katex from 'katex';
import 'katex/contrib/mhchem';

export default katex;
