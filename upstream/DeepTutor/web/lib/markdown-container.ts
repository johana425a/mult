/**
 * In which quote and in which list item a place of a Markdown text stands.
 *
 * What the app puts on lines of its own, such as a display formula, has to begin
 * every one of them like the lines around it: `> ` in a quote, three spaces below
 * `1. `. Without that the quote ends there, and so does the list: its next item
 * was then drawn as plain text.
 */

export interface Container {
  /** How every further line of the same block begins. */
  lead: string;
  /** What is written on the line before the place, without the marks of quotes and list items. */
  before: string;
  /** How many columns the text of the line stands to the right of `lead`. */
  indent: number;
  /** The line is code, because it begins a block four columns or more to the right of `lead`. */
  isCode: boolean;
  /** Text of the same block, without the quote marks that its further lines begin with. */
  inside: (text: string) => string;
}

interface Line {
  /** The marks up to the last quote mark, as the next line has to repeat them. */
  lead: string;
  quotes: number;
  /** The list items that begin on this line, outermost first: before the first quote mark and behind the last one. */
  outer: Item[];
  items: Item[];
  /** Where the text of the line begins, and its column behind the last quote mark. */
  text: number;
  column: number;
}

interface Item {
  mark: number;
  content: number;
}

const ITEM = /^(?:[-*+]|\d{1,9}[.)])(?=[ \t]|$)/;
/** Text that begins a block even when the line above is not blank. */
const BLOCK_START = /^(?:#{1,6}[ \t]|\$\$)/;

/** The column behind the spaces and tabs of `space`, when they begin at column `from`. */
const behind = (space: string, from: number) =>
  [...space].reduce((column, char) => (char === "\t" ? column + 4 - (column % 4) : column + 1), from);

function readLine(line: string): Line {
  const read: Line = { lead: "", quotes: 0, outer: [], items: [], text: 0, column: 0 };
  for (;;) {
    const [space] = /^[ \t]*/.exec(line.slice(read.text))!;
    const rest = line.slice(read.text + space.length);
    const column = behind(space, read.column);
    const mark = rest.startsWith(">") ? ">" : ITEM.exec(rest)?.[0];
    read.text += space.length;
    if (!mark) return { ...read, column };
    const [gap] = /^[ \t]*/.exec(rest.slice(mark.length))!;
    if (mark === ">") {
      if (!read.quotes) read.outer = read.items;
      read.lead += `${" ".repeat(column)}> `;
      read.quotes += 1;
      read.items = [];
      read.text += 1 + Math.min(gap.length, 1);
      read.column = 0;
      continue;
    }
    // More than four spaces behind the mark belong to the text of the item.
    const end = column + mark.length;
    const kept = behind(gap, end) > end + 4 ? gap.slice(0, 1) : gap;
    read.text += mark.length + kept.length;
    read.column = Math.max(behind(kept, end), end + 1);
    read.items = [...read.items, { mark: column, content: read.column }];
  }
}

/** The items that stay open when text or another item begins at `column`. */
const holding = (items: Item[], column: number) => items.filter((item) => item.content <= column);

/** Asks for the container of places in `text`, best from its beginning to its end. */
export function containersOf(text: string): (offset: number) => Container {
  // The list items that are open at the line that was read last, and those around its quote.
  let open: Item[] = [];
  let around: Item[] = [];
  let quotes = 0;
  let blank = true;
  let start = 0;
  let next = 0;
  let line = readLine("");
  let held = 0;
  let isCode = false;

  const readNext = () => {
    start = next;
    const end = text.indexOf("\n", start);
    const written = text.slice(start, end === -1 ? text.length : end);
    next = end === -1 ? Infinity : end + 1;
    line = readLine(written);
    const words = written.slice(line.text);
    if (line.quotes !== quotes) {
      if (!quotes) around = [...holding(open, line.outer[0]?.mark ?? line.lead.indexOf(">")), ...line.outer];
      open = line.quotes ? [] : around;
      quotes = line.quotes;
    }
    if (line.items.length) open = [...holding(open, line.items[0].mark), ...line.items];
    else if (words && (blank || BLOCK_START.test(words))) open = holding(open, line.column);
    held = holding(open, line.column).at(-1)?.content ?? 0;
    isCode = (blank || isCode) && line.column - held >= 4;
    blank = !words && !line.items.length;
  };

  return (offset) => {
    if (offset < start) {
      open = [];
      quotes = 0;
      blank = true;
      next = 0;
    }
    while (next <= offset) readNext();
    const { lead, quotes: depth, column } = line;
    return {
      lead: lead + " ".repeat(held),
      before: text.slice(start + line.text, offset),
      indent: column - held,
      isCode,
      inside: (body) =>
        depth ? body.replace(new RegExp(`\\n(?:[ \\t]*>[ \\t]?){1,${depth}}`, "g"), "\n") : body,
    };
  };
}
