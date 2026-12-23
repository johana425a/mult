/**
 * Is this piece of an answer a formula?
 *
 * The answers err on the side of the text: a fragment counts only when every
 * backslash token in it is a control sequence KaTeX knows, and a `$` that may be
 * a price stays a dollar sign.
 */

import { isKnownLatexCommand, isMathTriggerCommand } from "./latex-commands";
import { MASK } from "./markdown-code";

const CJK_RE =
  /[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}\p{Script=Hangul}]|(?![\x00-\x7f])\p{P}/u;
const CJK_LETTER_RE = /[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}\p{Script=Hangul}]/u;
export const LATEX_STRUCTURE_RE = /\\[a-zA-Z]+|[\^_]|\\\\/;
// Function names a writer may legitimately spell out inside a formula.
const MATH_WORDS = new Set([
  "sin",
  "cos",
  "tan",
  "cot",
  "sec",
  "csc",
  "log",
  "exp",
  "lim",
  "max",
  "min",
  "sup",
  "inf",
  "det",
  "dim",
  "gcd",
  "lcm",
  "mod",
  "arg",
]);

/** Every `\word` in the fragment is a control sequence KaTeX understands. */
export function commandsAreKnown(fragment: string): boolean {
  for (const match of fragment.matchAll(/\\([a-zA-Z]+)/g)) {
    if (!isKnownLatexCommand(match[1])) return false;
  }
  return true;
}

export function hasTriggerCommand(fragment: string): boolean {
  for (const match of fragment.matchAll(/\\([a-zA-Z]+)/g)) {
    if (isMathTriggerCommand(match[1], match.input[match.index + match[0].length])) return true;
  }
  return false;
}

export function bracesBalanced(fragment: string): boolean {
  let depth = 0;
  for (let i = 0; i < fragment.length; i += 1) {
    if (fragment[i] === "\\") {
      i += 1;
      continue;
    }
    if (fragment[i] === "{") depth += 1;
    else if (fragment[i] === "}") {
      depth -= 1;
      if (depth < 0) return false;
    }
  }
  return depth === 0;
}

const isFunction = (word: string) => MATH_WORDS.has(word.toLowerCase());
/** `sin`, and the names of substances: `ESI`, `NADH`, `cAMP`. */
const isFunctionOrName = (word: string) => isFunction(word) || /[A-Z].*[A-Z]/.test(word);

/**
 * A body with no LaTeX in it. Latin prose gives itself away with words: `x + y`,
 * `f(x)` and `E = mc` are formulas; "5 and the value of " is not.
 */
function plausiblePlainBody(value: string, allows: (word: string) => boolean): boolean {
  if (value.length > 60) return false;
  if (CJK_LETTER_RE.test(value)) {
    // "速度 = 路程/时间" is a formula a Chinese tutor writes; "5 和 " is the gap
    // between two prices. Require the shape of an equation, and keep it short.
    return value.length <= 40 && /[=+\-*/<>]/.test(value);
  }
  // `25、40、57` and `0.25–1.65` are numbers of a formula; the `5、` of "$5、$10" is not.
  if (CJK_RE.test(value) && (/^[^\P{P}([{+-]/u.test(value) || /[^\P{P})\]}′″%‰]$/u.test(value))) return false;
  return (value.match(/[A-Za-z]{3,}/g) ?? []).every(allows);
}

/** A body between marks that only a formula has: `\( \)`, `\[ \]`. */
export function plausibleMathBody(body: string, allows = isFunctionOrName): boolean {
  const value = body.trim();
  if (!value || value.length > 10_000 || value.includes(MASK) || /\n[ \t]*\n/.test(value)) return false;
  // Real LaTeX structure settles it, either way round.
  return LATEX_STRUCTURE_RE.test(value) ? commandsAreKnown(value) : plausiblePlainBody(value, allows);
}

/**
 * Would this body, between two dollar signs, be a formula rather than prose that
 * happens to stand between them? `next` is what follows the second sign: a digit
 * there is another price (`$5/$10`), a letter another variable (`$HOME:$PATH`).
 */
export function plausibleDollarBody(body: string, next = ""): boolean {
  if (body.length > 1_000) return false;
  const priceBehind = /^\d/.test(next);
  if (LATEX_STRUCTURE_RE.test(body)) return !(priceBehind && /^\s*\d/.test(body)) && plausibleMathBody(body);
  if (priceBehind || /^\s*[/,;:]/.test(body)) return false;
  // remark-math's own shape test: no space just inside the signs. A loose body
  // has to work harder to be believed, because it is overwhelmingly currency.
  if (/^\s|\s$/.test(body)) return !CJK_RE.test(body) && plausibleMathBody(body, isFunction);
  if (/^[\w{]/.test(next)) return plausibleMathBody(body, isFunction);
  // `$velocity$` and `$rate = distance / time$`, but not `$HOME is set$`.
  const isOneTerm = !/\s/.test(body) || /[=+*/<>]/.test(body);
  return plausibleMathBody(body, isOneTerm ? () => true : isFunctionOrName);
}

/**
 * `\[` and `\]` are also CommonMark's escapes for literal square brackets, so
 * a bare reference marker `\[1\]` arrives looking exactly like display math.
 * Demand more than a plausible body: real structure, or at least an operator
 * joining two terms.
 */
export function looksLikeDisplayMath(body: string): boolean {
  if (!plausibleMathBody(body)) return false;
  if (LATEX_STRUCTURE_RE.test(body)) return true;
  return /[=+\-*/<>]/.test(body) && /[A-Za-z0-9]/.test(body);
}

/**
 * `A+BC=(A+B)(A+C)` — an expression with no LaTeX command in it at all, so
 * nothing in the string itself distinguishes maths from a line of code.
 *
 * Only consulted when the surrounding document already contains real maths:
 * in a page about Boolean algebra a backticked `A + AB = A` is a formula, and
 * leaving it in a monospace box next to three rendered siblings looks more
 * broken than leaving all four unrendered.
 */
export function looksLikePlainMathExpression(value: string): boolean {
  if (value.length > 60) return false;
  if (!/^[A-Za-z0-9+\-*/=^_(){}[\]., <>|']+$/.test(value)) return false;
  if (!/[+\-*/=]/.test(value)) return false;
  // Operators that only exist in programming languages.
  if (/[=!<>]=|=>|->|&&|\|\||\+\+|--|\/\//.test(value)) return false;
  // `a[i]` is a subscript in code; maths writes `a_i`.
  if (/\[[A-Za-z_][A-Za-z0-9_]*\]/.test(value)) return false;
  // `MAX_LEN` is an identifier; `a_1` is a subscript.
  if (/[A-Za-z]{2,}_[A-Za-z]{2,}/.test(value)) return false;

  // Multi-letter runs are variables juxtaposed for multiplication (`AB`, `BCD`)
  // or named functions — never lowercase words like `npm run dev`.
  const words = value.match(/[A-Za-z]{2,}/g) ?? [];
  return words.every(
    (word) =>
      MATH_WORDS.has(word.toLowerCase()) ||
      (word.length <= 4 && word === word.toUpperCase()),
  );
}
