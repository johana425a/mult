/**
 * Puts display formulas where remark-math reads them.
 *
 * remark-math takes `$$` at the beginning of a line for a fence and draws
 * everything up to a line with nothing but `$$` as one formula, inside the quote
 * or list item it belongs to. Models also write `$$a = b\\` / `c = d$$`, go on
 * behind the last fence, or forget it: the rest of the answer was then drawn as
 * source.
 *
 * Every function here hands the formulas it has settled to `keep`, which puts
 * them out of reach of the steps that follow.
 */

import { commandsAreKnown, LATEX_STRUCTURE_RE, looksLikeDisplayMath } from "./latex-plausible";
import { type Container, containersOf } from "./markdown-container";

interface Spot extends Container {
  /** What is written there now. */
  source: string;
  /** The rest of the line behind it. */
  after: string;
}

/** Writes a display formula for the place where `spot.source` stands. */
export type PlaceDisplay = (body: string, spot: Spot) => string;
type Keep = (formula: string) => string;

export const onLinesOfItsOwn: PlaceDisplay = (body, { lead, before, after, indent }) => {
  const formula = ["$$", ...body.split("\n"), "$$"].join(`\n${lead}`);
  if (!lead) return `\n${formula}\n`;
  // A blank line would draw the items of a list apart.
  const own = !before.trim() && indent < 4;
  return (own ? "" : `\n${lead}`) + formula + (after.trim() ? `\n${lead}` : "");
};

/**
 * The same without moving a line, for a preview that follows the editor line
 * by line. A formula that stands alone and has room for it keeps its fences;
 * any other goes on its first line. The lines it does not need stay blank.
 */
export const onTheSameLines: PlaceDisplay = (body, { lead, before, after, source, isCode }) => {
  if (isCode) return source;
  const fenced = ["$$", ...body.split("\n"), "$$"];
  const room = source.split("\n").length;
  const alone = !before.trim() && !after.trim() && fenced.length <= room;
  const lines = alone ? fenced : [`$$${body.replace(/\s*\n\s*/g, " ")}$$`];
  while (lines.length < room) lines.push("");
  return lines.join(`\n${lead}`);
};

/** A cell of a table and bold text end with their line, so a formula in them stays on it. */
const staysInside = ({ before, after, source }: Spot) =>
  !source.includes("\n") && (before.startsWith("|") || (/[*_]$/.test(before) && /^[*_]/.test(after)));

function placed(body: string, spot: Spot, place: PlaceDisplay): string {
  if (!staysInside(spot)) return place(body, spot);
  // A `|` would end the cell of a table.
  return `$$${spot.before.startsWith("|") ? body.replace(/(?<!\\)\|/g, "\\vert ") : body}$$`;
}

const restOfLine = (text: string, from: number) => {
  const end = text.indexOf("\n", from);
  return text.slice(from, end === -1 ? text.length : end);
};

/** Places every formula that `pattern` finds. Its first group is the formula. */
function placeAll(
  text: string,
  pattern: RegExp,
  isFormula: (body: string) => boolean,
  place: PlaceDisplay,
  keep: Keep,
): string {
  const containerAt = containersOf(text);
  let out = "";
  let at = 0;
  for (const match of text.matchAll(pattern)) {
    const [source, written] = match;
    const container = containerAt(match.index);
    const body = container.inside(written).trim();
    if (!isFormula(body)) continue;
    const end = match.index + source.length;
    out += text.slice(at, match.index) + keep(placed(body, { ...container, source, after: restOfLine(text, end) }, place));
    at = end;
  }
  return out + text.slice(at);
}

/** `\[ … \]`, but not the line break with a distance in `a \\[4pt] b`. */
export const placeBrackets = (text: string, place: PlaceDisplay, keep: Keep) =>
  placeAll(text, /(?<!\\)\\\[((?:(?!(?<!\\)\\\[)[\s\S])*?)(?<!\\)\\\]/g, looksLikeDisplayMath, place, keep);

/**
 * `\begin{aligned} ... \end{aligned}` written with no delimiters around it —
 * common from models that assume the host renders full LaTeX.
 */
export const placeEnvironments = (text: string, place: PlaceDisplay, keep: Keep) =>
  placeAll(text, /(\\begin\{([a-zA-Z*]+)\}[\s\S]*?\\end\{\2\})/g, commandsAreKnown, place, keep);

// A formula between two lines that hold nothing but a `$`.
const LONE_DOLLARS_RE = /^([ \t>]*)\$([ \t]*\n(?:(?![ \t>]*\$?[ \t]*$).*\n)+[ \t>]*)\$(?=[ \t]*$)/gm;
// editor.md examples write `$$ \( … \) $$`; the inner pair goes.
const DOUBLED_RE = /\$\$(\s*)\\[([]([\s\S]*?)\\[)\]](\s*)\$\$/g;
const PARAGRAPH_END_RE = /\n[ \t>]*\n/g;

export function placeFences(text: string, place: PlaceDisplay, keep: Keep): string {
  const source = text
    .replace(LONE_DOLLARS_RE, (match, marks: string, body: string) =>
      LATEX_STRUCTURE_RE.test(body) ? `${marks}$$${body}$$` : match,
    )
    .replace(DOUBLED_RE, (_match, start: string, body: string, end: string) =>
      `$$${start}${body.replace(/^[ \t]+|[ \t]+$/g, "")}${end}$$`,
    );
  const containerAt = containersOf(source);
  let out = "";
  let at = 0;
  const copyTo = (end: number) => {
    out += source.slice(at, end);
    at = end;
  };
  const settle = (formula: string, end: number) => {
    out += keep(formula);
    at = end;
  };

  for (let open = source.indexOf("$$"); open !== -1; open = source.indexOf("$$", at)) {
    if (source[open - 1] === "\\") {
      copyTo(open + 1);
      continue;
    }
    copyTo(open);
    const container = containerAt(open);
    const isFence = !container.before.trim();
    const close = source.indexOf("$$", open + 2);
    PARAGRAPH_END_RE.lastIndex = open;
    const paragraphEnd = PARAGRAPH_END_RE.exec(source)?.index ?? Infinity;

    if (close !== -1 && close < paragraphEnd) {
      const end = close + 2;
      const written = source.slice(open, end);
      const after = restOfLine(source, end);
      const alone = isFence && !after.trim();
      const body = container.inside(source.slice(open + 2, close));
      const settled = body.includes("\n")
        ? alone &&
          container.indent < 4 &&
          /^[ \t]*\n[\s\S]*\n[ \t]*$/.test(body) &&
          written.split("\n").every((line, index) => !index || line.startsWith(container.lead))
        : !alone || !body.trim();
      settle(settled ? written : placed(body.trim(), { ...container, source: written, after }, place), end);
    } else if (!isFence) {
      // A sign in a sentence. The rest of a formula that is still arriving stays as it is.
      if (close === -1 && paragraphEnd === Infinity) settle(source.slice(open), source.length);
      else copyTo(open + 2);
    } else if (close !== -1 && !restOfLine(source, open + 2).trim() && isAloneOnItsLine(source, close)) {
      // A formula with blank lines in it.
      settle(source.slice(open, close + 2), close + 2);
    } else if (paragraphEnd === Infinity) {
      settle(source.slice(open), source.length);
    } else {
      // Nothing closes it: it ends with its paragraph.
      const body = container.inside(source.slice(open + 2, paragraphEnd)).trim();
      const spot = { ...container, source: source.slice(open, paragraphEnd), after: "" };
      if (looksLikeDisplayMath(body)) settle(placed(body, spot, place), paragraphEnd);
      else settle("\\$\\$", open + 2);
    }
  }
  return out + source.slice(at);
}

function isAloneOnItsLine(text: string, fence: number): boolean {
  const start = text.lastIndexOf("\n", fence - 1) + 1;
  return !/[^ \t>]/.test(text.slice(start, fence)) && !restOfLine(text, fence + 2).trim();
}
