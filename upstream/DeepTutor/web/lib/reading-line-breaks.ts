/**
 * Which line breaks of a unit are drawn.
 *
 * The reader shows a unit's text with its own line breaks (`pre-wrap`), and
 * draws headings, pictures, quotes and list items as blocks between them. A
 * break next to such a block is one break too many: the block already starts a
 * new line, and a heading or picture already has its margin. Drawn as well, the
 * blank lines around "# Title" leave a hole of three lines under each heading.
 *
 * The breaks in the returned set stay in the DOM, collapsed, because saved
 * highlights are resolved against the unit's exact text.
 */

export type LineShape =
  /** Not drawn at all. */
  | "hidden"
  | "blank"
  /** A block with a margin of its own: a heading, a picture, a rule. */
  | "spaced"
  /** A block without one: a quote, a list item. */
  | "block"
  | "text";

/** Lines whose leading line break is collapsed, by line index. */
export function collapsedLineBreaks(shapes: LineShape[]): Set<number> {
  const collapsed = new Set<number>();
  let previous: LineShape | null = null;
  let blanks: number[] = [];
  let hiddenBetween = false;

  shapes.forEach((shape, index) => {
    if (shape === "hidden") {
      collapsed.add(index);
      hiddenBetween = true;
      return;
    }
    if (shape === "blank") {
      blanks.push(index);
      return;
    }
    if (previous === null || previous === "spaced" || shape === "spaced") {
      // The start of the page, or a margin that already separates the two.
      [...blanks, index].forEach((row) => collapsed.add(row));
    } else {
      // Blank lines on both sides of a hidden line are one gap, not two.
      const drawn = hiddenBetween ? blanks.slice(0, 1) : blanks;
      blanks.slice(drawn.length).forEach((row) => collapsed.add(row));
      if (previous === "block") collapsed.add(drawn[0] ?? index);
    }
    previous = shape;
    blanks = [];
    hiddenBetween = false;
  });
  blanks.forEach((row) => collapsed.add(row));
  return collapsed;
}
