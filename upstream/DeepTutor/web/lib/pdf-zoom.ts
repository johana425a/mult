import { browserStorage } from "@/shared/storage";

/** Size of a PDF page against the width of the reader; 1 fits the page to it. */
export const PDF_ZOOM_STEPS = [0.5, 0.67, 0.8, 0.9, 1, 1.1, 1.25, 1.5, 1.75, 2, 2.5, 3];
export const FIT_WIDTH = 1;
const KEY = "dt.reader.pdfZoom";

export function loadPdfZoom(): number {
  const kept = Number(browserStorage.readRaw("local", KEY));
  return PDF_ZOOM_STEPS.includes(kept) ? kept : FIT_WIDTH;
}

export function savePdfZoom(zoom: number): void {
  browserStorage.writeRaw("local", KEY, String(zoom));
}

export function nextPdfZoom(zoom: number, direction: 1 | -1): number {
  const at = PDF_ZOOM_STEPS.indexOf(zoom) + direction;
  return PDF_ZOOM_STEPS[Math.min(PDF_ZOOM_STEPS.length - 1, Math.max(0, at))];
}

/** A page of a large zoom would need several hundred MB as a bitmap. */
const MAX_BITMAP_PIXELS = 2 ** 24;
export function bitmapScale(width: number, height: number, screenScale: number): number {
  return Math.min(screenScale, Math.sqrt(MAX_BITMAP_PIXELS / Math.max(1, width * height)));
}
