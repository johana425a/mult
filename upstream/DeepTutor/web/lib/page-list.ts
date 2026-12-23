/** Pages the way people write them: "12–30, 45". */
export function writePages(pages: readonly number[], separator = ", "): string {
  const runs: [number, number][] = [];
  for (const page of [...new Set(pages)].sort((a, b) => a - b)) {
    const run = runs.at(-1);
    if (run && run[1] === page - 1) run[1] = page;
    else runs.push([page, page]);
  }
  return runs
    .map(([first, last]) => (first === last ? `${first}` : `${first}–${last}`))
    .join(separator);
}

const RANGE = /(\d+)\s*[页頁]?\s*(?:[-‐‑–—−~〜至到]|to)\s*第?\s*(\d+)|(\d+)/gi;

/**
 * The pages named in a text, of a document with `count` of them: "12-30, 45",
 * "第 3、5–8 页", "第１２页到第３０页". The text is read at every key, so "12-3"
 * may be on its way to "12-30" and names only page 12.
 */
export function readPages(text: string, count: number): number[] {
  const pages = new Set<number>();
  for (const [, from, to, one] of text.normalize("NFKC").matchAll(RANGE)) {
    const start = Number(from ?? one);
    const written = Number(to ?? start);
    const end = written < start && to.length < from.length ? start : written;
    const last = Math.min(Math.max(start, end), count);
    for (let page = Math.max(1, Math.min(start, end)); page <= last; page += 1)
      pages.add(page);
  }
  return [...pages].sort((a, b) => a - b);
}
