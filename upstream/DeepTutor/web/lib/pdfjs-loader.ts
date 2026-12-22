/**
 * Single place pdf.js is loaded and configured.
 *
 * The library and its worker are ~1.5 MB together, so they are imported
 * dynamically: a user who never opens the reader never downloads them. The
 * promise is memoised, so the many pages of one document share one module
 * instance and one worker.
 *
 * The worker URL is built with `new URL(..., import.meta.url)` rather than a
 * hand-written public path, which lets the bundler fingerprint and serve the
 * worker file itself — a hard-coded `/pdf.worker.mjs` would have to be copied
 * into `public/` by a build step and would break the moment the version bumps.
 *
 * Both the library and its worker use the `legacy` build. The default worker
 * calls newer ECMAScript methods such as `Map.prototype.getOrInsertComputed`
 * that are absent in some supported browsers and embedded webviews. There,
 * the worker can fail with
 *
 *   this._requestsByChunk.getOrInsertComputed is not a function
 *
 * and the document never renders — silently, since the failure happens in the
 * worker. The legacy worker includes core-js polyfills for those methods. The
 * extra code is loaded only when a user opens a PDF.
 */

import type * as PdfjsModule from "pdfjs-dist";

export type Pdfjs = typeof PdfjsModule;
export type PdfDocument = Awaited<ReturnType<Pdfjs["getDocument"]>["promise"]>;
export type PdfPageProxy = Awaited<ReturnType<PdfDocument["getPage"]>>;

/**
 * What PDF.js fetches while it reads a file, by the option that names it.
 * `scripts/copy-pdfjs-assets.mjs` publishes these folders of the package.
 */
const PDFJS_ASSET_PATHS = {
  // OpenJPEG/JBIG2/QCMS, for JPEG2000 and other formats not decoded in pure JS.
  wasmUrl: "/pdfjs/wasm/",
  // Chinese, Japanese and Korean text that names its characters by a standard
  // table. Without the tables a textbook with such fonts is an empty page.
  cMapUrl: "/pdfjs/cmaps/",
  // Helvetica, Times and the like, which a file may use without bringing them.
  standardFontDataUrl: "/pdfjs/standard_fonts/",
  // The CMYK profile of printed books.
  iccUrl: "/pdfjs/iccs/",
} as const;

let pending: Promise<Pdfjs> | null = null;

export function loadPdfjs(): Promise<Pdfjs> {
  if (pending) return pending;
  pending = (async () => {
    const pdfjs = await import("pdfjs-dist/legacy/build/pdf.mjs");
    if (!pdfjs.GlobalWorkerOptions.workerSrc) {
      // Use the legacy worker for its polyfills, matching the library build
      // above. API/worker version mismatches arise from different pdfjs-dist
      // releases, not from choosing different builds of the same release.
      pdfjs.GlobalWorkerOptions.workerSrc = new URL(
        "pdfjs-dist/legacy/build/pdf.worker.min.mjs",
        import.meta.url,
      ).toString();
    }
    return pdfjs;
  })().catch((error) => {
    // Do not cache a failure: a transient chunk-load error must not disable the
    // reader for the rest of the session.
    pending = null;
    throw error;
  });
  return pending;
}

/** Absolute same-origin URLs of the files above, for `getDocument`. */
export function pdfjsAssetUrls(): Record<keyof typeof PDFJS_ASSET_PATHS, string> {
  if (typeof window === "undefined") return { ...PDFJS_ASSET_PATHS };
  return Object.fromEntries(
    Object.entries(PDFJS_ASSET_PATHS).map(([option, folder]) => [
      option,
      new URL(folder, window.location.href).toString(),
    ]),
  ) as Record<keyof typeof PDFJS_ASSET_PATHS, string>;
}

/**
 * Device-pixel scale for crisp canvas rendering, bounded.
 *
 * Uncapped DPR on a 3× phone screen makes a full-page canvas large enough to be
 * dropped by mobile Safari's canvas memory limit, which shows as a blank page
 * rather than an error — hence the cap.
 */
export function outputScale(): number {
  if (typeof window === "undefined") return 1;
  return Math.min(2, Math.max(1, window.devicePixelRatio || 1));
}
