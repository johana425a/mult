/**
 * Where the code is in a Markdown text.
 *
 * The app repairs what models write before it is drawn: formulas, citations,
 * stray HTML, headings. None of that may touch code, which the learner reads
 * and copies as it is. This module is the only one that decides what is code.
 *
 * A fence may stand in a list item or a quote. One that is not closed, as in an
 * answer that is still arriving, lasts to the end of the text: a repair that
 * does not run is better than changed code.
 */
const MARKS = /^(?:[ \t>]|[-*+][ \t]|\d{1,9}[.)][ \t])*/;
const FENCE = new RegExp(`${MARKS.source}(\`{3,}(?=[^\`]*$)|~{3,})(.*)$`);
const CODE_SPAN = /(?<!`)(`+)(?!`)(?:(?!\n[ \t]*\n)[\s\S])*?(?<!`)\1(?!`)/g;

export interface MaskedText {
  masked: string;
  restore: (value: string) => string;
}

function* blocks(content: string): Generator<{ code: boolean; text: string }> {
  let lines: string[] = [];
  let open = "";
  for (const line of content.split("\n")) {
    const [, marker = "", info = ""] = FENCE.exec(line) ?? [];
    if (open) {
      lines.push(line);
      if (marker[0] !== open[0] || marker.length < open.length || info.trim()) continue;
      yield { code: true, text: lines.join("\n") };
      lines = [];
      open = "";
    } else if (marker) {
      if (lines.length) yield { code: false, text: lines.join("\n") };
      lines = [line];
      open = marker;
    } else {
      lines.push(line);
    }
  }
  if (lines.length) yield { code: Boolean(open), text: lines.join("\n") };
}

/** Begins and ends every placeholder. No text of an answer holds it. */
export const MASK = "\u0000";

/** Keeps pieces of a text out of reach of the next replacements. Labels must differ when they are nested. */
export function keeper(label: string): { keep: (text: string) => string; restore: MaskedText["restore"] } {
  const kept: string[] = [];
  return {
    keep: (text) => `\u0000${label}_${kept.push(text) - 1}\u0000`,
    restore: (value) =>
      value.replace(new RegExp(`\\u0000${label}_(\\d+)\\u0000`, "g"), (match, index: string) => kept[Number(index)] ?? match),
  };
}

/** Put every match out of reach of the next replacements. */
export function maskSpans(content: string, spans: RegExp, label: string): MaskedText {
  const { keep, restore } = keeper(label);
  return { masked: content.replace(spans, keep), restore };
}

export function maskCodeBlocks(content: string, label = "CODE_BLOCK"): MaskedText {
  if (!content.includes("```") && !content.includes("~~~")) return { masked: content, restore: (value) => value };
  const { keep, restore } = keeper(label);
  // The placeholder stands in the quote or list item of the block.
  const masked = [...blocks(content)].map(({ code, text }) => {
    if (!code) return text;
    const [marks] = MARKS.exec(text)!;
    return marks + keep(text.slice(marks.length));
  });
  return { masked: masked.join("\n"), restore };
}

export function maskCodeSpans(content: string, label = "CODE_SPAN"): MaskedText {
  return maskSpans(content, CODE_SPAN, label);
}
