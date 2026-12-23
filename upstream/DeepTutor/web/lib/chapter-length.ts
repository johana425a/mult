/**
 * How long the text of each chapter of a book is to be (ADR 0109): the least and the
 * most, in characters or words. A side without a limit is 0.
 */
export type ChapterLength = [number, number];

/** As the learner reads and types it: "600–800", "700", "600–" or "–800". */
export function chapterLengthText(length?: ChapterLength | null): string {
  if (!length) return "";
  const [least, most] = length;
  return least === most ? String(least) : `${least || ""}–${most || ""}`;
}

/** The length in what the learner typed. `null` when there is no number in it. */
export function readChapterLength(typed: string): ChapterLength | null {
  // A Japanese or Chinese keyboard types full-width digits.
  const text = typed.normalize("NFKC").replace(/(\d),(?=\d{3})/g, "$1");
  const [first, second] = (text.match(/\d+/g) ?? []).map(Number);
  if (first === undefined) return null;
  if (second !== undefined) return [first, second];
  if (/\d\s*[-–—~〜到至]/.test(text)) return [first, 0];
  if (/[-–—~〜到至]\s*\d/.test(text)) return [0, first];
  return [first, first];
}
