/**
 * Turn the maths an LLM actually writes into the maths remark-math can parse.
 *
 * Nothing in the product tells a model which delimiters to use, so one answer
 * arrives as `$x$`, the next as `\(x\)`, the next with the formula in a code
 * span, and the next with no delimiters at all. remark-math only understands
 * `$...$` and `$$...$$`, so everything else reached the reader as raw source —
 * "the LaTeX didn't render". At the same time remark-math's `$` rule is loose
 * enough to swallow prose ("$5 and $10" renders as one formula, both dollar
 * signs gone), which is the same bug seen from the other side — "the $$ got
 * eaten".
 *
 * This module is the single place that reconciles the two. It runs before the
 * markdown parser and leaves behind only `$...$` / `$$...$$` spans remark-math
 * will read the way the writer meant, with every other `$` escaped so it stays
 * a dollar sign.
 *
 * Everything here is deliberately conservative: code blocks and code spans are
 * masked before any rewrite, a bare fragment is only wrapped when every
 * backslash token in it is a control sequence KaTeX knows, and an ambiguous
 * `$` is left as text rather than guessed into a formula.
 */

import { isKnownLatexCommand, isMathTriggerCommand } from "./latex-commands";
import { onLinesOfItsOwn, onTheSameLines, placeBrackets, type PlaceDisplay, placeEnvironments, placeFences } from "./latex-display";
import {
  bracesBalanced,
  commandsAreKnown,
  hasTriggerCommand,
  looksLikePlainMathExpression,
  plausibleDollarBody,
  plausibleMathBody,
} from "./latex-plausible";
import { keeper, MASK, maskCodeBlocks, type MaskedText, maskSpans } from "./markdown-code";

const INLINE_CODE_SPAN_RE = /(`+)([^`\n]+?)\1/g;
const INLINE_MATH_RE = /\$(?!\s)(?:\\.|[^$\n])*?(?<!\s)\$/g;
const BRACKETED_MATH_RE = /\\\[[\s\S]*?\\\]|\\\([\s\S]*?\\\)/g;

/** A code span whose contents are a formula, not code. */
function backtickedLatex(inner: string, mathContext: boolean): string | null {
  const value = inner.trim();
  if (!value || value.includes(MASK)) return null;

  // The model wrapped an already-delimited formula in backticks.
  const displayWrapped = /^\$\$([\s\S]+)\$\$$/.exec(value);
  if (displayWrapped) return `$$${displayWrapped[1].trim()}$$`;
  const inlineWrapped = /^\$([^$]+)\$$/.exec(value);
  if (inlineWrapped) return `$${inlineWrapped[1].trim()}$`;

  // Bare LaTeX in a code span — `\overline{A+B}=\bar{A}\bar{B}`. Demanding a
  // trigger command keeps `$PATH`, `npm run dev` and `a[i] = b` as code.
  if (value.includes("$")) return null;
  if (!hasTriggerCommand(value)) {
    return mathContext && looksLikePlainMathExpression(value)
      ? `$${value}$`
      : null;
  }
  if (!commandsAreKnown(value) || !bracesBalanced(value)) return null;
  return `$${value}$`;
}

// ---------------------------------------------------------------------------
// delimiter conversion
// ---------------------------------------------------------------------------

/**
 * `\\(x\\)` — a JSON escape that survived one decode too few. Only rewritten
 * when both halves are doubled, so a genuine `\\` line break is left alone.
 */
function normalizeDoubledDelimiters(text: string): string {
  let result = text;
  if (/\\\\\(/.test(result) && /\\\\\)/.test(result)) {
    result = result.replace(/\\\\([()])/g, "\\$1");
  }
  if (/\\\\\[/.test(result) && /\\\\\]/.test(result)) {
    result = result.replace(/\\\\([[\]])/g, "\\$1");
  }
  return result;
}

/** `\( … \)` is a formula, unless the two are the escaped parentheses of a text. */
function convertParenDelimiters(text: string, keep: (formula: string) => string): string {
  return text.replace(/(?<!\\)\\\(([^\n]*?)(?<!\\)\\\)/g, (match, expr: string, offset: number) => {
    if (expr.includes("$") || !plausibleMathBody(expr)) return match;
    // A `|` would end the cell of a table.
    const row = /^[\s>]*\|/.test(text.slice(text.lastIndexOf("\n", offset) + 1, offset + 1));
    return keep(`$${row ? expr.trim().replace(/(?<!\\)\|/g, "\\vert ") : expr.trim()}$`);
  });
}

// ---------------------------------------------------------------------------
// bare LaTeX
// ---------------------------------------------------------------------------

const MATH_PUNCTUATION = new Set([
  "+",
  "-",
  "*",
  "/",
  "=",
  "^",
  "_",
  "<",
  ">",
  "(",
  ")",
  "[",
  "]",
  ",",
  ".",
  "!",
  "'",
  ":",
  ";",
]);

/**
 * After a space, does the formula continue? An operator, a digit, a control
 * sequence or a lone variable keeps it going; an English word ends it, so
 * `\alpha is large` wraps only `\alpha`.
 */
function continuesAfterSpace(line: string, spaceIndex: number): boolean {
  const next = line[spaceIndex + 1];
  if (!next) return false;
  if (next === "\\") {
    const cmd = /^\\([a-zA-Z]+)/.exec(line.slice(spaceIndex + 1));
    return !cmd || isKnownLatexCommand(cmd[1]);
  }
  if (/[0-9]/.test(next)) return true;
  if ("+-*/=^_<>".includes(next)) return true;
  if (/[A-Za-z]/.test(next)) {
    const after = line[spaceIndex + 2];
    return !after || !/[A-Za-z]/.test(after);
  }
  return false;
}

// A group that is never closed would otherwise be read to the end of the line
// again for every command after it.
const LONGEST_BARE_FORMULA = 2000;

function scanFragmentEnd(
  line: string,
  start: number,
  stopAtPipe: boolean,
): number {
  let i = start;
  let depth = 0;

  const limit = Math.min(line.length, start + LONGEST_BARE_FORMULA);
  while (i < limit) {
    const ch = line[i];

    if (ch === "\\") {
      const cmd = /^\\([a-zA-Z]+)/.exec(line.slice(i));
      if (cmd) {
        if (!isKnownLatexCommand(cmd[1])) break;
        i += cmd[0].length;
        continue;
      }
      // `\{`, `\\`, `\,` — an escaped single character.
      if (i + 1 >= line.length) break;
      i += 2;
      continue;
    }

    if (ch === "{") {
      depth += 1;
      i += 1;
      continue;
    }
    if (ch === "}") {
      if (depth === 0) break;
      depth -= 1;
      i += 1;
      continue;
    }

    // Inside a group anything goes — `\text{速度}` is legitimate.
    if (depth > 0) {
      if (ch === "`" || ch === "$" || ch === "|" || ch === "@") break;
      i += 1;
      continue;
    }

    if (/[A-Za-z0-9]/.test(ch) || MATH_PUNCTUATION.has(ch)) {
      i += 1;
      continue;
    }
    if (ch === "|") {
      if (stopAtPipe) break;
      i += 1;
      continue;
    }
    if (ch === " ") {
      if (!continuesAfterSpace(line, i)) break;
      i += 1;
      continue;
    }
    break;
  }

  if (depth !== 0 || (i >= limit && limit < line.length)) return start;
  // Trailing sentence punctuation belongs to the prose, not the formula.
  while (i > start && " ,.;:!".includes(line[i - 1])) i -= 1;
  return i;
}

/** `2\pi` — a coefficient written straight onto the command. */
function scanFragmentStart(line: string, commandIndex: number): number {
  let i = commandIndex;
  while (i > 0 && /[0-9]/.test(line[i - 1])) i -= 1;
  return i;
}

function wrapBareLatexInLine(line: string): string {
  if (!line.includes("\\")) return line;

  const stopAtPipe = /^\s*\|/.test(line);
  let out = "";
  let i = 0;

  while (i < line.length) {
    if (line[i] !== "\\") {
      out += line[i];
      i += 1;
      continue;
    }

    const cmd = /^\\([a-zA-Z]+)/.exec(line.slice(i));
    if (!cmd || !isMathTriggerCommand(cmd[1], line[i + cmd[0].length])) {
      const width = cmd ? cmd[0].length : 2;
      out += line.slice(i, i + width);
      i += width;
      continue;
    }

    const start = scanFragmentStart(line, i);
    const end = scanFragmentEnd(line, i, stopAtPipe);
    const fragment = line.slice(start, end);

    if (
      end <= i ||
      fragment.includes("$") ||
      fragment.includes("`") ||
      fragment.includes(MASK) ||
      !commandsAreKnown(fragment) ||
      !bracesBalanced(fragment)
    ) {
      out += cmd[0];
      i += cmd[0].length;
      continue;
    }

    out = out.slice(0, out.length - (i - start)) + `$${fragment}$`;
    i = end;
  }

  return out;
}

// ---------------------------------------------------------------------------
// stray dollars
// ---------------------------------------------------------------------------

/** Rewrite each formula between dollar signs, and each `$` that delimits none. */
function mapDollars(
  text: string,
  formula: (body: string, sign: "$" | "$$") => string,
  stray: string,
): string {
  let out = "";
  let i = 0;

  while (i < text.length) {
    const ch = text[i];

    if (ch === "\\") {
      out += text.slice(i, i + 2);
      i += 2;
      continue;
    }

    if (ch !== "$") {
      out += ch;
      i += 1;
      continue;
    }

    if (text.startsWith("$$", i)) {
      const close = text.indexOf("$$", i + 2);
      if (close === -1) {
        // Still streaming, or genuinely unbalanced: leave it as written.
        out += text.slice(i);
        break;
      }
      out += formula(text.slice(i + 2, close), "$$");
      i = close + 2;
      continue;
    }

    const lineEnd = text.indexOf("\n", i + 1);
    const limit = lineEnd === -1 ? text.length : lineEnd;
    const close = text.indexOf("$", i + 1);

    if (close === -1 || close > limit) {
      // No partner on this line. A lone `$` is currency more often than an
      // unfinished formula, but escaping one mid-stream would flash a
      // backslash at the reader, so leave it: remark-math needs the pair too.
      out += "$";
      i += 1;
      continue;
    }

    const body = text.slice(i + 1, close);
    if (!plausibleDollarBody(body, text.slice(close + 1, close + 2))) {
      out += stray;
      i += 1;
      continue;
    }

    out += formula(body, "$");
    i = close + 1;
  }

  return out;
}

/**
 * Escape every `$` that is not delimiting a formula.
 *
 * remark-math pairs dollar signs greedily across a line, so "$5 and $10"
 * renders as the formula "5 and " with both dollars consumed. Left alone that
 * is silent data loss, and it only bites the messages that happen to take the
 * rich renderer — which is why it reads as random.
 */
function escapeStrayDollars(text: string): { text: string; hasFormula: boolean } {
  let hasFormula = false;
  const escaped = mapDollars(
    text,
    (body, sign) => {
      if (sign === "$$") return `$$${body}$$`;
      hasFormula = true;
      return `$${body.trim()}$`;
    },
    "\\$",
  );
  return { text: escaped, hasFormula };
}

/** Put the formulas out of reach of a repair that is for prose. Code is masked before. */
export function maskFormulas(content: string, label: string): MaskedText {
  const dollars = keeper(label);
  const brackets = maskSpans(content, BRACKETED_MATH_RE, `${label}_BRACKETS`);
  return {
    masked: mapDollars(brackets.masked, (body, sign) => dollars.keep(sign + body + sign), "$"),
    restore: (value) => brackets.restore(dollars.restore(value)),
  };
}

// ---------------------------------------------------------------------------
// entry points
// ---------------------------------------------------------------------------

function normalizeProse(text: string, mathContext: boolean, place: PlaceDisplay): string {
  // Unwrap first: this is the one step that reads code spans rather than
  // hiding them.
  const unwrapped = text.replace(
    INLINE_CODE_SPAN_RE,
    (match, _ticks: string, inner: string) =>
      backtickedLatex(inner, mathContext) ?? match,
  );
  const code = maskSpans(unwrapped, INLINE_CODE_SPAN_RE, "CODE");

  // What is settled as a formula is not looked at again.
  const { keep, restore } = keeper("FORMULA");
  let result = placeFences(normalizeDoubledDelimiters(code.masked), place, keep);
  result = placeBrackets(result, place, keep);
  result = convertParenDelimiters(result, keep);

  const inline = maskSpans(result, INLINE_MATH_RE, "INLINE");
  result = placeEnvironments(inline.masked, place, keep);
  result = result.split("\n").map(wrapBareLatexInLine).join("\n");
  result = escapeStrayDollars(inline.restore(result)).text;

  return code.restore(restore(result));
}

/**
 * Rewrite a model's maths into delimiters remark-math reads correctly.
 * Idempotent: running it on its own output is a no-op. With `keepLines`, every
 * line of the text stays the line it was.
 */
export function normalizeMathMarkup(content: string, { keepLines = false } = {}): string {
  if (!content) return content;
  const value = String(content);
  // Decided once for the whole document, not per paragraph: the evidence that
  // a page is about maths is usually in a different paragraph from the
  // undecorated expression that needs the benefit of the doubt.
  const mathContext =
    /\$\$/.test(value) ||
    hasInlineMathCandidate(value) ||
    hasBareLatexTrigger(value);
  const code = maskCodeBlocks(value);
  return code.restore(normalizeProse(code.masked, mathContext, keepLines ? onTheSameLines : onLinesOfItsOwn));
}

/**
 * Does a `$...$` pair in this text read as a formula? The decision is the one
 * `escapeStrayDollars` makes, so renderer routing and rendering agree.
 */
export function hasInlineMathCandidate(content: string): boolean {
  return content.includes("$") && escapeStrayDollars(content).hasFormula;
}

/**
 * Does this text contain bare LaTeX `normalizeMathMarkup` would wrap? Used to
 * route between the cheap renderer and the KaTeX one, so it has to agree with
 * the normaliser: under-reporting means the formula never reaches KaTeX, while
 * over-reporting only costs a plugin load.
 */
export function hasBareLatexTrigger(content: string): boolean {
  if (!content.includes("\\")) return false;
  for (const match of content.matchAll(/\\([a-zA-Z]+)/g)) {
    if (isMathTriggerCommand(match[1], match.input[match.index + match[0].length])) return true;
  }
  return false;
}
