/**
 * What a toolbar button or a shortcut does to the draft.
 *
 * Every button used to paste a sample ("**bold**", "\n# ") over the selection,
 * so pressing Bold on a sentence deleted the sentence. A format now keeps the
 * selected text and works on it; without a selection it leaves the cursor
 * where the text belongs.
 */
export type TextFormat =
  /** Marks around the selection; pressing again takes them off. */
  | { kind: "wrap"; before: string; after: string }
  /** A mark at the start of each selected line; pressing again takes it off. */
  | { kind: "line"; prefix: string }
  /** Marks on lines of their own around the selected lines. */
  | { kind: "fence"; before: string; after: string }
  /** `[selection](https://)`, with the address selected for typing over. */
  | { kind: "address"; before: string; url: string }
  /** A sample on lines of its own, after the selection. */
  | { kind: "block"; text: string };

export interface FormattedText {
  content: string;
  selectionStart: number;
  selectionEnd: number;
}

/** A heading, quote, bullet, number or task mark at the start of a line. */
const LINE_MARK = /^(?:#{1,6} |> |- \[[ xX]\] |[-*+] |\d+\. )/;

export function applyTextFormat(
  content: string,
  start: number,
  end: number,
  format: TextFormat,
): FormattedText {
  switch (format.kind) {
    case "wrap":
      return wrapSelection(content, start, end, format.before, format.after);
    case "line":
      return markLines(content, start, end, format.prefix);
    case "fence":
      return fenceLines(content, start, end, format.before, format.after);
    case "address": {
      const text = content.slice(start, end);
      const opening = `${format.before}${text}](`;
      // Nothing selected: the words come first, so the cursor waits for them.
      const cursor = text
        ? start + opening.length
        : start + format.before.length;
      return {
        content: `${content.slice(0, start)}${opening}${format.url})${content.slice(end)}`,
        selectionStart: cursor,
        selectionEnd: text ? cursor + format.url.length : cursor,
      };
    }
    case "block":
      return insertBlock(content, end, format.text);
  }
}

function wrapSelection(
  content: string,
  start: number,
  end: number,
  before: string,
  after: string,
): FormattedText {
  // "**word **" is not bold in Markdown, so spaces at the edges stay outside.
  const raw = content.slice(start, end);
  const text = raw.trim();
  const from = text ? start + raw.indexOf(text) : start;
  const to = text ? from + text.length : end;

  const outside =
    marksEndingAt(content, from, before) && marksStartingAt(content, to, after);
  if (outside) {
    return {
      content: `${content.slice(0, from - before.length)}${content.slice(from, to)}${content.slice(to + after.length)}`,
      selectionStart: from - before.length,
      selectionEnd: to - before.length,
    };
  }
  const inside =
    to - from > before.length + after.length &&
    marksStartingAt(content, from, before) &&
    marksEndingAt(content, to, after);
  if (inside) {
    const inner = content.slice(from + before.length, to - after.length);
    return {
      content: `${content.slice(0, from)}${inner}${content.slice(to)}`,
      selectionStart: from,
      selectionEnd: from + inner.length,
    };
  }
  return {
    content: `${content.slice(0, from)}${before}${content.slice(from, to)}${after}${content.slice(to)}`,
    selectionStart: from + before.length,
    selectionEnd: to + before.length,
  };
}

/** Exactly this mark and no longer run: the "*" of "**bold**" is not italic. */
function marksStartingAt(content: string, at: number, mark: string): boolean {
  return (
    content.startsWith(mark, at) &&
    runLength(content, at, 1, mark[0]) === mark.length
  );
}

function marksEndingAt(content: string, at: number, mark: string): boolean {
  return (
    at >= mark.length &&
    content.startsWith(mark, at - mark.length) &&
    runLength(content, at - 1, -1, mark[0]) === mark.length
  );
}

function runLength(
  content: string,
  from: number,
  step: 1 | -1,
  character: string,
): number {
  let length = 0;
  for (let at = from; content[at] === character; at += step) length += 1;
  return length;
}

/** The whole lines a selection touches. */
function lineRange(content: string, start: number, end: number) {
  const from = content.lastIndexOf("\n", start - 1) + 1;
  // A selection that ends at the start of a line does not include that line.
  const last = end > start && content[end - 1] === "\n" ? end - 1 : end;
  const newline = content.indexOf("\n", last);
  return { from, to: newline === -1 ? content.length : newline };
}

function markLines(
  content: string,
  start: number,
  end: number,
  prefix: string,
): FormattedText {
  const { from, to } = lineRange(content, start, end);
  const lines = content.slice(from, to).split("\n");
  const numbered = /^\d+\. $/.test(prefix);
  const isMarked = (line: string) =>
    numbered ? /^\d+\. /.test(line) : line.match(LINE_MARK)?.[0] === prefix;
  const written = lines.filter((line) => line.trim());
  const remove = written.length > 0 && written.every(isMarked);

  let number = 0;
  const next = lines.map((line) => {
    if (!line.trim() && lines.length > 1) return line;
    const text = line.replace(LINE_MARK, "");
    if (remove) return text;
    number += 1;
    return `${numbered ? `${number}. ` : prefix}${text}`;
  });

  const text = next.join("\n");
  const changed = `${content.slice(0, from)}${text}${content.slice(to)}`;
  if (start === end) {
    // The cursor stays at the same letter of its line.
    const cursor = Math.max(from, start + text.length - (to - from));
    return { content: changed, selectionStart: cursor, selectionEnd: cursor };
  }
  return {
    content: changed,
    selectionStart: from,
    selectionEnd: from + text.length,
  };
}

function fenceLines(
  content: string,
  start: number,
  end: number,
  before: string,
  after: string,
): FormattedText {
  if (start === end) {
    const block = insertBlock(content, end, `${before}\n\n${after}`);
    const cursor = block.selectionStart - after.length - 1;
    return { ...block, selectionStart: cursor, selectionEnd: cursor };
  }
  const { from, to } = lineRange(content, start, end);
  const text = content.slice(from, to);
  const cursor = from + before.length + 1;
  return {
    content: `${content.slice(0, from)}${before}\n${text}\n${after}${content.slice(to)}`,
    selectionStart: cursor,
    selectionEnd: cursor + text.length,
  };
}

/** A block needs an empty line on both sides, or Markdown joins it to the text. */
function insertBlock(content: string, at: number, text: string): FormattedText {
  const { from, to } = lineRange(content, at, at);
  const place = content.slice(from, to).trim() ? to : from;
  const above = content.slice(0, place).trimEnd();
  const below = content.slice(to).trimStart();
  const opening = above ? `${above}\n\n` : "";
  const cursor = opening.length + text.length;
  return {
    content: `${opening}${text}\n${below ? `\n${below}` : ""}`,
    selectionStart: cursor,
    selectionEnd: cursor,
  };
}
