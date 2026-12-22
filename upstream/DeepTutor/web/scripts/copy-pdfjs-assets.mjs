import { cpSync, existsSync, mkdirSync, rmSync } from "node:fs";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const webRoot = path.resolve(
  path.dirname(fileURLToPath(import.meta.url)),
  "..",
);
const packageDir = path.join(webRoot, "node_modules", "pdfjs-dist");
const targetRoot = path.join(webRoot, "public", "pdfjs");
/** Named in lib/pdfjs-loader.ts, where the reader hands them to PDF.js. */
const FOLDERS = ["wasm", "cmaps", "standard_fonts", "iccs"];

/**
 * Copy what PDF.js fetches at runtime into Next's public asset tree.
 *
 * PDF.js keeps its image decoders, character tables and standard fonts outside
 * its JS bundles. Next's standalone tracing does not include those package
 * files automatically, so released builds otherwise show blank pages: scans in
 * JPEG2000, and Chinese text whose fonts are not embedded.
 */
export function copyPdfjsAssets() {
  for (const folder of FOLDERS) {
    const sourceDir = path.join(packageDir, folder);
    if (!existsSync(sourceDir)) {
      throw new Error(
        `Missing PDF.js assets at ${sourceDir}. Run npm install first.`,
      );
    }
    const targetDir = path.join(targetRoot, folder);
    rmSync(targetDir, { recursive: true, force: true });
    mkdirSync(targetDir, { recursive: true });
    cpSync(sourceDir, targetDir, { recursive: true });
  }
}

if (import.meta.url === pathToFileURL(process.argv[1] ?? "").href) {
  copyPdfjsAssets();
}
