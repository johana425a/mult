import { parseFragment } from 'parse5';
import type { PPTElement, PPTImageElement, PPTLineElement, PPTTextElement, PPTTableElement } from '@openmaic/dsl';
import { plotAt, plotOf, type PlottedImage } from './plot.js';
import type { GeneratedSceneContent, GeneratedSlideContent } from './scene-types.js';

/** Generated teaching slides use the same native coordinates in preview and video. */
export const GENERATED_SLIDE_LAYOUT = Object.freeze({
  width: 1000, height: 562.5, margin: 50, edge: 36, gap: 16, minimumFontSize: 24,
});
/** Letters of a page that would otherwise lose a few lines to a second page. 20 px of 1000 is 19 pt on a usual slide. */
const LETTER_SIZES = [24, 22, 20] as const;

export class SlideLayoutError extends Error {
  constructor(public readonly code: 'SLIDE_LAYOUT_OVERFLOW' | 'SLIDE_LAYOUT_UNSUPPORTED', message: string) {
    super(`${code}: ${message}`);
    this.name = 'SlideLayoutError';
  }
}

export interface ImageDimensions { width: number; height: number }
export interface SlideLayoutOptions {
  /** Entries may be indexed by the original image id or its resolved src. */
  imageDimensions?: ReadonlyMap<string, ImageDimensions>;
}
/** Size of the letters, and the least width at which a picture that is not very high may be shown. */
type LayoutOptions = SlideLayoutOptions & { letters?: number; picture?: number };
const PICTURE_WIDTHS = [420, 320] as const;
/** How far the box a model writes for a picture may be from the picture's proportions: rounded numbers, not another shape. */
const ROUNDED_BOX = 0.02;

function validDimensions(value: ImageDimensions | undefined): value is ImageDimensions {
  return !!value && Number.isFinite(value.width) && Number.isFinite(value.height) &&
    value.width > 0 && value.height > 0;
}

function base64Bytes(value: string): Uint8Array {
  const alphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/';
  const clean = value.replace(/\s/g, '');
  if (!/^[A-Za-z0-9+/]*={0,2}$/.test(clean)) return new Uint8Array();
  const result: number[] = [];
  let accumulator = 0, bits = 0;
  for (const char of clean.replace(/=+$/, '')) {
    accumulator = (accumulator << 6) | alphabet.indexOf(char);
    bits += 6;
    if (bits >= 8) { bits -= 8; result.push((accumulator >> bits) & 255); }
  }
  return Uint8Array.from(result);
}

/** Read intrinsic dimensions locally. Never fetch an asset or trust its authored box. */
export function imageDimensionsFromDataUrl(src: string): ImageDimensions | undefined {
  const match = /^data:image\/([^;,]+)([^,]*),([\s\S]*)$/.exec(src);
  if (!match) return undefined;
  const mime = match[1].toLowerCase();
  if (mime === 'svg+xml') {
    try {
      const svg = match[2].includes(';base64')
        ? new TextDecoder().decode(base64Bytes(match[3])) : decodeURIComponent(match[3]);
      const tag = /<svg\b[^>]*>/i.exec(svg)?.[0] ?? '';
      const viewBox = /\bviewBox\s*=\s*["']\s*[-\d.]+\s+[-\d.]+\s+([\d.]+)\s+([\d.]+)\s*["']/i.exec(tag);
      const width = /\bwidth\s*=\s*["']([\d.]+)(?:px)?["']/i.exec(tag);
      const height = /\bheight\s*=\s*["']([\d.]+)(?:px)?["']/i.exec(tag);
      const result = width && height ? { width: +width[1], height: +height[1] }
        : viewBox ? { width: +viewBox[1], height: +viewBox[2] } : undefined;
      return validDimensions(result) ? result : undefined;
    } catch { return undefined; }
  }
  if (!match[2].includes(';base64')) return undefined;
  const bytes = base64Bytes(match[3]);
  const u16 = (offset: number) => (bytes[offset] << 8) | bytes[offset + 1];
  const u32 = (offset: number) => bytes[offset] * 16777216 + bytes[offset + 1] * 65536 +
    bytes[offset + 2] * 256 + bytes[offset + 3];
  let result: ImageDimensions | undefined;
  if (bytes.length >= 24 && bytes[0] === 137 && bytes[1] === 80 && bytes[2] === 78 && bytes[3] === 71) {
    result = { width: u32(16), height: u32(20) };
  } else if (bytes.length >= 10 && bytes[0] === 71 && bytes[1] === 73 && bytes[2] === 70) {
    result = { width: bytes[6] | (bytes[7] << 8), height: bytes[8] | (bytes[9] << 8) };
  } else if (bytes[0] === 255 && bytes[1] === 216) {
    for (let offset = 2; offset + 8 < bytes.length;) {
      if (bytes[offset] !== 255) break;
      const marker = bytes[offset + 1];
      if (marker === 216 || marker === 1) { offset += 2; continue; }
      if (marker === 217 || marker === 218) break;
      const size = u16(offset + 2);
      if (size < 2 || offset + size + 2 > bytes.length) break;
      if ([192, 193, 194, 195, 197, 198, 199, 201, 202, 203, 205, 206, 207].includes(marker)) {
        result = { width: u16(offset + 7), height: u16(offset + 5) }; break;
      }
      offset += size + 2;
    }
  } else if (bytes.length >= 30 && bytes[0] === 82 && bytes[1] === 73 && bytes[8] === 87 && bytes[9] === 69) {
    const kind = String.fromCharCode(...bytes.slice(12, 16));
    if (kind === 'VP8X') {
      result = { width: 1 + bytes[24] + (bytes[25] << 8) + (bytes[26] << 16),
        height: 1 + bytes[27] + (bytes[28] << 8) + (bytes[29] << 16) };
    } else if (kind === 'VP8 ' && bytes.length >= 30 && bytes[23] === 157 && bytes[24] === 1 && bytes[25] === 42) {
      result = { width: (bytes[26] | bytes[27] << 8) & 16383,
        height: (bytes[28] | bytes[29] << 8) & 16383 };
    } else if (kind === 'VP8L' && bytes.length >= 25 && bytes[20] === 47) {
      result = { width: 1 + (bytes[21] | (bytes[22] & 63) << 8),
        height: 1 + ((bytes[22] >> 6) | bytes[23] << 2 | (bytes[24] & 15) << 10) };
    }
  }
  return validDimensions(result) ? result : undefined;
}

type HtmlNode = { nodeName: string; value?: string; childNodes?: HtmlNode[]; attrs?: { name: string; value: string }[] };
function textLines(html: string): string[] {
  let text = '';
  function visit(node: HtmlNode) {
    if (node.nodeName === '#text') text += node.value ?? '';
    else if (node.nodeName === 'br') text += '\n';
    else {
      for (const child of node.childNodes ?? []) visit(child);
      if (['p', 'div', 'li', 'h1', 'h2', 'h3'].includes(node.nodeName)) text += '\n';
    }
  }
  visit(parseFragment(html) as unknown as HtmlNode);
  return text.replace(/\n$/, '').split('\n');
}

/** The space of a formula drawn by KaTeX, in em of its own letters: its lines below each other, a fraction as wide as its wider half. */
function formulaSpace(html: string): { width: number; height: number } | undefined {
  const SCALES = [0.5, 0.6, 0.7, 0.8, 0.9, 1, 1.2, 1.44, 1.728, 2.074, 2.488];
  const classes = (node: HtmlNode) => (node.attrs?.find((attr) => attr.name === 'class')?.value ?? '').split(/\s+/);
  const length = (node: HtmlNode, name: string) => +(new RegExp(`(?:^|;)\\s*${name}\\s*:\\s*(-?[\\d.]+)em`)
    .exec(node.attrs?.find((attr) => attr.name === 'style')?.value ?? '')?.[1] ?? 0);
  const find = (node: HtmlNode, name: string): HtmlNode | undefined => classes(node).includes(name) ? node
    : (node.childNodes ?? []).reduce<HtmlNode | undefined>((found, child) => found ?? find(child, name), undefined);
  const width = (node: HtmlNode): number => {
    if (node.nodeName === '#text') return Array.from((node.value ?? '').replace(/[\u200b\s]/g, '')).reduce((sum, char) => sum +
      (/[\u0370-\u03ff]/.test(char) ? 0.65 : /[\u2000-\u2bff]/.test(char) ? 0.85 : glyphWidth(char) * 0.95), 0);
    const names = classes(node), children = node.childNodes ?? [];
    if (names.includes('strut') || names.includes('pstrut') || names.includes('vlist-s')) return 0;
    const own = length(node, 'margin-left') + length(node, 'margin-right') + length(node, 'padding-left') +
      (names.includes('nulldelimiter') ? 0.12 : names.includes('delimsizing') ? 0.35 : 0);
    const parts = children.map(width);
    const inner = names.includes('vlist') || names.includes('vlist-t') ? Math.max(0, ...parts) : parts.reduce((sum, part) => sum + part, 0);
    const size = names.includes('sizing') ? names.flatMap((name) => /^(?:reset-)?size(\d+)$/.exec(name)?.[1] ?? []).map((n) => SCALES[+n - 1]) : [];
    return Math.max(inner * (size.length === 2 ? size[1] / size[0] : 1), length(node, 'width'), length(node, 'min-width')) + own;
  };
  const height = (node: HtmlNode): number => Math.max(classes(node).includes('strut') ? length(node, 'height') : 0, ...(node.childNodes ?? []).map(height));
  const drawn = find(parseFragment(html) as unknown as HtmlNode, 'katex-html');
  if (!drawn) return undefined;
  const lines: HtmlNode[][] = [[]];
  for (const child of drawn.childNodes ?? []) if (classes(child).includes('newline')) lines.push([]); else lines[lines.length - 1].push(child);
  const filled = lines.filter((line) => line.length);
  if (!filled.length) return undefined;
  return { width: Math.max(...filled.map((line) => line.reduce((sum, node) => sum + width(node), 0))),
    height: filled.reduce((sum, line) => sum + Math.max(1.2, ...line.map(height)), 0) };
}

/** Raise small generated fonts to the size of the page's letters; never change the wording. */
function readableText(element: PPTTextElement, letters: number = GENERATED_SLIDE_LAYOUT.minimumFontSize): PPTTextElement {
  const minimum = GENERATED_SLIDE_LAYOUT.minimumFontSize;
  let found = false;
  const content = element.content.replace(/font-size\s*:\s*([\d.]+)px/gi, (full, number) => {
    found = true;
    const size = Math.round(Math.max(minimum, +number) * letters / minimum);
    return size === +number || (letters === minimum && +number >= minimum) ? full : `font-size: ${size}px`;
  });
  if (/font-size\s*:\s*[^;"']*(?:em|rem|pt|%)/i.test(content)) {
    throw new SlideLayoutError('SLIDE_LAYOUT_UNSUPPORTED', `Text ${element.id} uses an unmeasurable font unit; use px.`);
  }
  return { ...element, content: found ? content : `<div style="font-size: ${letters}px;">${content}</div>` };
}

function maximumFont(html: string): number {
  const sizes = Array.from(html.matchAll(/font-size\s*:\s*([\d.]+)px/gi), (match) => +match[1]);
  return sizes.length ? Math.max(...sizes) : GENERATED_SLIDE_LAYOUT.minimumFontSize;
}

/** Widths in em, each the widest of Arial, Segoe UI (the letters of Microsoft YaHei) and Inter. */
const GLYPH_WIDTHS = new Map(Object.entries({ "'|.,:;!ijlI ": 0.3, '()[]{}/\\frt-*"`·°²³¹': 0.42, 'Jcksvxyz?': 0.58, '0123456789abdeghnopquL$_#': 0.62,
  'ABCEFKPRSTVXYZ=+<>~^×÷±w': 0.75, 'DGHNOQU&': 0.82, 'MWm%@': 0.98 }).flatMap(([letters, width]) => [...letters].map(letter => [letter, width] as const)));
const glyphWidth = (char: string) => GLYPH_WIDTHS.get(char) ?? (char.codePointAt(0)! > 255 ? 1 : 0.75);

/** Lines of one paragraph: words stay whole, a closing mark stays with the character before it. */
function wrappedLines(line: string, available: number, font: number, spacing: number): number {
  const width = (text: string) => Array.from(text).reduce((sum, char) => sum + glyphWidth(char) * font + spacing, 0);
  let count = 1, used = 0;
  for (const part of line.match(/\s+|[（《「『【〔]*[\u2e80-\uffff][，。、；：！？）》」』】〕]*|[^\s\u2e80-\uffff]+/gu) ?? []) {
    const size = width(part);
    if (used + size <= available) used += size;
    else if (/^\s/.test(part)) used = available;
    else if (size <= available) { count += 1; used = size; }
    else for (const char of part) {
      const one = width(char);
      if (used + one > available) { count += 1; used = 0; }
      used += one;
    }
  }
  return count;
}

/** Conservative painted bounds include the renderer's 10px padding and paragraph gaps. */
function textHeight(element: PPTTextElement, width: number, outerPadding = 10): number {
  const font = maximumFont(element.content);
  const lineHeight = Math.max(1.5, element.lineHeight ?? 1.5);
  const available = width - 2 * outerPadding;
  if (available < font * 2) throw new SlideLayoutError('SLIDE_LAYOUT_OVERFLOW', `Text ${element.id} has no readable width.`);
  const heavy = /<(?:strong|b|h[1-6])\b|font-weight\s*:\s*(?:bold|[6-9]00)/i.test(element.content) ? 1.07 : 1;
  const count = textLines(element.content).reduce((sum, line) =>
    sum + wrappedLines(line, available / heavy, font, Math.max(0, element.wordSpace ?? 0)), 0);
  const paragraphCount = (element.content.match(/<(?:p|li|h[1-3])\b/gi) ?? []).length;
  return Math.ceil(2 * outerPadding + count * font * lineHeight + paragraphCount * Math.max(5, element.paragraphSpace ?? 5) + 2);
}

function dimensionsForImage(element: PPTImageElement, options: SlideLayoutOptions): ImageDimensions {
  const dimensions = options.imageDimensions?.get(element.src) ?? options.imageDimensions?.get(element.id) ??
    imageDimensionsFromDataUrl(element.src);
  if (!validDimensions(dimensions)) {
    throw new SlideLayoutError('SLIDE_LAYOUT_UNSUPPORTED', `Image ${element.id} has no intrinsic dimensions; provide source width and height.`);
  }
  if (element.clip) throw new SlideLayoutError('SLIDE_LAYOUT_UNSUPPORTED', `Generated source image ${element.id} is cropped.`);
  return dimensions;
}

/** Measure generated tables as one semantic block, preserving every cell and span. */
function readableTable(element: PPTTableElement, width: number, letters: number = GENERATED_SLIDE_LAYOUT.minimumFontSize): PPTTableElement {
  const fail = (message: string): never => {
    throw new SlideLayoutError('SLIDE_LAYOUT_UNSUPPORTED', `Table ${element.id}: ${message}`);
  };
  const widths = element.colWidths;
  if (!widths.length || widths.some(value => !Number.isFinite(value) || value <= 0) || !element.data.length) {
    return fail('requires positive column widths and nonempty rows.');
  }
  const total = widths.reduce((sum, value) => sum + value, 0);
  const colWidths = widths.map(value => value / total);
  const occupied = element.data.map(() => Array(widths.length).fill(false));
  const rowHeights = element.data.map((_, row) => Math.max(40 * letters / GENERATED_SLIDE_LAYOUT.minimumFontSize,
    Number.isFinite(element.cellMinHeight) ? element.cellMinHeight : 0,
    Number.isFinite(element.rowHeights?.[row]) ? element.rowHeights![row] : 0));
  const pixels = (value: unknown, label: string): number => {
    if (typeof value === 'number') {
      if (Number.isFinite(value) && value >= 0) return value;
      return fail(`invalid numeric ${label}.`);
    }
    if (typeof value !== 'string') return fail(`invalid ${label} type; use a pixel value.`);
    const match = /^([\d.]+)(px|pt)?$/.exec(value.trim());
    if (!match || !Number.isFinite(+match[1])) return fail(`unmeasurable ${label}.`);
    return +match[1] * (match[2] === 'pt' ? 4 / 3 : 1);
  };
  const data = element.data.map((row, rowIndex) => {
    let column = 0;
    return row.map(cell => {
      while (occupied[rowIndex][column]) column++;
      const colspan = cell.colspan ?? 1, rowspan = cell.rowspan ?? 1;
      if (!Number.isInteger(colspan) || !Number.isInteger(rowspan) || colspan < 1 || rowspan < 1 ||
        column + colspan > widths.length || rowIndex + rowspan > element.data.length) {
        return fail(`invalid span in cell ${cell.id}.`);
      }
      for (let r = rowIndex; r < rowIndex + rowspan; r++) for (let c = column; c < column + colspan; c++) {
        if (occupied[r][c]) return fail(`overlapping span in cell ${cell.id}.`);
        occupied[r][c] = true;
      }
      const cellWidth = colWidths.slice(column, column + colspan).reduce((a, b) => a + b, 0) * width;
      column += colspan;
      const font = Math.round(Math.max(GENERATED_SLIDE_LAYOUT.minimumFontSize,
        cell.style?.fontsize ? pixels(cell.style.fontsize, 'font size') : 0) * letters / GENERATED_SLIDE_LAYOUT.minimumFontSize);
      const rawPadding: unknown = cell.padding ?? '6px 8px';
      const padding = typeof rawPadding === 'number' ? [pixels(rawPadding, 'cell padding')]
        : typeof rawPadding === 'string' ? rawPadding.trim().split(/\s+/).map(value => pixels(value, 'cell padding'))
        : fail('invalid cell padding type; use a pixel value.');
      if (!padding.length || padding.length > 4) return fail('invalid cell padding.');
      const top = padding[0], right = padding[1] ?? top;
      const bottom = padding[2] ?? top, left = padding[3] ?? right;
      // A page is laid out again after a correction or when two short pages are joined. A second wrapper
      // would count as a line of its own and make every row of the table taller each time.
      const bare = /^<div style="font-size: \d+px;">([\s\S]*)<\/div>$/.exec(cell.text)?.[1] ?? cell.text;
      const inner = /font-size/i.test(bare) ? readableText({ id: cell.id, type: 'text', left: 0, top: 0, width: cellWidth, height: 1, rotate: 0,
        content: bare, defaultFontName: '', defaultColor: '' }, letters).content : bare;
      const text: PPTTextElement = { id: cell.id, type: 'text', left: 0, top: 0, width: cellWidth, height: 1,
        rotate: 0, content: `<div style="font-size: ${font}px;">${inner}</div>`,
        defaultFontName: cell.style?.fontname ?? 'Arial', defaultColor: cell.style?.color ?? '#222222' };
      // StaticTable applies the cell's own padding, not BaseTextElement's
      // additional 10px inset. Counting both bloated each row and created
      // unnecessary continuation pages even when every cell stayed readable.
      const needed = textHeight(text, cellWidth - left - right, 0) + top + bottom;
      const existing = rowHeights.slice(rowIndex, rowIndex + rowspan).reduce((a, b) => a + b, 0);
      if (needed > existing) rowHeights[rowIndex + rowspan - 1] += needed - existing;
      return { ...cell, text: text.content, padding: `${top}px ${right}px ${bottom}px ${left}px`,
        style: { ...cell.style, fontsize: `${font}px` } };
    });
  });
  return { ...element, width, height: rowHeights.reduce((a, b) => a + b, 0), colWidths, rowHeights, data };
}

const FORMULA_WRAPPER = '<div style="font-size: 24px;">';
/** KaTeX draws its letters 1.21 times as large as the text around them. */
const FORMULA_LETTERS = 1.21;
type LaidOutElement = Extract<PPTElement, { type: 'text' | 'image' | 'latex' | 'video' | 'table' | 'chart' }>;
function sized(element: PPTElement, width: number, availableHeight: number, options: LayoutOptions): LaidOutElement {
  const letters = options.letters ?? GENERATED_SLIDE_LAYOUT.minimumFontSize;
  if (('rotate' in element && element.rotate) || (element.type === 'text' && element.vertical)) {
    throw new SlideLayoutError('SLIDE_LAYOUT_UNSUPPORTED', `Rotated or vertical element ${element.id} requires an explicit layout.`);
  }
  if (element.type === 'text') {
    const readable = readableText(element, letters);
    return { ...readable, width, height: textHeight(readable, width) };
  }
  if (element.type === 'table') return readableTable(element, width, letters);
  if (element.type === 'chart') {
    const { labels, legends, series } = element.data;
    if (!labels.length || !series.length || legends.length !== series.length ||
      series.some(row => row.length !== labels.length || row.some(value => !Number.isFinite(value)))) {
      throw new SlideLayoutError('SLIDE_LAYOUT_UNSUPPORTED', `Chart ${element.id} needs matching labels, legends and finite data.`);
    }
    // A native chart is already an indivisible, measurable content block.
    // Preserve its complete data and give the renderer a readable label size.
    if (width < 480) throw new SlideLayoutError('SLIDE_LAYOUT_OVERFLOW', `Chart ${element.id} needs a wider readable row.`);
    const height = Math.max(260, element.height);
    if (height > availableHeight) throw new SlideLayoutError('SLIDE_LAYOUT_OVERFLOW', `Chart ${element.id} needs its own readable page.`);
    return { ...element, width, height, options: { ...element.options, fontSize: 24 } };
  }
  if (element.type === 'image') {
    const dimensions = dimensionsForImage(element, options);
    const ratio = dimensions.width / dimensions.height;
    // Fit uniformly. Both axes derive from the source, not from the model's box.
    const targetWidth = Math.min(width, Math.max(320, element.width), availableHeight * ratio);
    return { ...element, width: targetWidth, height: targetWidth / ratio, fixedRatio: true };
  }
  if (element.type === 'latex') {
    // Reserve the full row and a readable base font; a long atomic formula must
    // fail instead of being hidden by the renderer's shrink-to-fit behavior.
    const font = letters * FORMULA_LETTERS;
    if (!element.html) {
      if (element.latex.length * letters > width * 1.2) {
        throw new SlideLayoutError('SLIDE_LAYOUT_OVERFLOW', `Formula ${element.id} (${element.latex}) needs a wider page or an explicit line break.`);
      }
      return { ...element, width, height: Math.max(80, element.height) };
    }
    const space = formulaSpace(element.html);
    if (!space) throw new SlideLayoutError('SLIDE_LAYOUT_UNSUPPORTED', `Formula ${element.id} has no measurable KaTeX display.`);
    // The renderer fits the formula to its box; a tenth smaller is still easy to read.
    if (space.width * font > width * 1.1) {
      throw new SlideLayoutError('SLIDE_LAYOUT_OVERFLOW', `Formula ${element.id} (${element.latex}) needs a wider page or an explicit line break.`);
    }
    return { ...element, width, height: Math.ceil(space.height * font + 2),
      ...(element.html.startsWith(FORMULA_WRAPPER) ? {} : { html: `${FORMULA_WRAPPER}${element.html}</div>` }) };
  }
  if (element.type === 'video') {
    if (element.width > width || element.height > availableHeight) {
      throw new SlideLayoutError('SLIDE_LAYOUT_OVERFLOW', `Video ${element.id} needs its own readable page.`);
    }
    return { ...element };
  }
  // Moving diagram primitives independently would break their meaning.
  throw new SlideLayoutError('SLIDE_LAYOUT_UNSUPPORTED', `Element ${element.id} (${element.type}) needs a grouped layout; content was retained.`);
}

type Bounds = { left: number; top: number; right: number; bottom: number };
type LayoutUnit = { elements: PPTElement[]; atomic: boolean; index: number; bounds: Bounds };
function unionBounds(bounds: Bounds[]): Bounds {
  return { left: Math.min(...bounds.map((b) => b.left)), top: Math.min(...bounds.map((b) => b.top)),
    right: Math.max(...bounds.map((b) => b.right)), bottom: Math.max(...bounds.map((b) => b.bottom)) };
}
function intersects(a: Bounds, b: Bounds, gap = 0): boolean {
  return a.left <= b.right + gap && b.left <= a.right + gap && a.top <= b.bottom + gap && b.top <= a.bottom + gap;
}

/** Local coordinates determine the path; width is stroke thickness, not its span. */
function lineBounds(element: PPTLineElement): Bounds {
  const isPair = (point: unknown): point is [number, number] => Array.isArray(point) && point.length === 2 &&
    point.every((number) => typeof number === 'number' && Number.isFinite(number));
  if (!isPair(element.start) || !isPair(element.end) || !Array.isArray(element.points) || element.points.length !== 2 ||
    element.points.some((point) => !['', 'arrow', 'dot'].includes(point))) {
    throw new SlideLayoutError('SLIDE_LAYOUT_UNSUPPORTED', `Line ${element.id} requires local start/end pairs and points containing only empty, arrow, or dot.`);
  }
  const pairs = [element.start, element.end, element.broken, element.broken2, element.curve,
    ...(element.cubic ?? [])].filter((point): point is [number, number] => point !== undefined);
  if (pairs.some((point) => !Array.isArray(point) || point.length !== 2 || point.some((n) => !Number.isFinite(n))) ||
    !Number.isFinite(element.width) || element.width <= 0) {
    throw new SlideLayoutError('SLIDE_LAYOUT_UNSUPPORTED', `Line ${element.id} requires finite local start/end/control pairs and a positive stroke width.`);
  }
  const xs = [element.start[0], element.end[0]], ys = [element.start[1], element.end[1]];
  if (element.broken) { xs.push(element.broken[0]); ys.push(element.broken[1]); }
  else if (element.broken2) {
    if (Math.max(...xs) >= Math.max(...ys)) xs.push(element.broken2[0]); else ys.push(element.broken2[1]);
  } else if (element.curve) { xs.push(element.curve[0]); ys.push(element.curve[1]); }
  else if (element.cubic) {
    xs.push(element.cubic[0][0], element.cubic[1][0]); ys.push(element.cubic[0][1], element.cubic[1][1]);
  }
  // Control hulls conservatively enclose Bezier paths, like the native renderer.
  // Markers are 3*max(2, stroke) square and rotate with the path; reserve their hull.
  const padding = element.points.some(Boolean) ? 3 * Math.max(2, element.width) : element.width / 2;
  const shadow = element.shadow;
  const horizontal = shadow ? Math.abs(shadow.h) + shadow.blur : 0;
  const vertical = shadow ? Math.abs(shadow.v) + shadow.blur : 0;
  return { left: element.left + Math.min(...xs) - padding - horizontal,
    right: element.left + Math.max(...xs) + padding + horizontal,
    top: element.top + Math.min(...ys) - padding - vertical,
    bottom: element.top + Math.max(...ys) + padding + vertical };
}
function elementBounds(element: PPTElement): Bounds {
  if (element.type === 'line') return lineBounds(element);
  const angle = (element.rotate ?? 0) * Math.PI / 180;
  const cx = element.left + element.width / 2, cy = element.top + element.height / 2;
  const points = [[-1, -1], [-1, 1], [1, -1], [1, 1]].map(([x, y]) => ({
    x: cx + x * element.width / 2 * Math.cos(angle) - y * element.height / 2 * Math.sin(angle),
    y: cy + x * element.width / 2 * Math.sin(angle) + y * element.height / 2 * Math.cos(angle),
  }));
  return { left: Math.min(...points.map((p) => p.x)), right: Math.max(...points.map((p) => p.x)),
    top: Math.min(...points.map((p) => p.y)), bottom: Math.max(...points.map((p) => p.y)) };
}

/**
 * The part of a text box that letters can stand in: the renderer keeps 10px free on every side and
 * leaves a gap below the last paragraph. Boxes that only touch or share these empty edges read well.
 */
function letterBounds(element: PPTElement): Bounds {
  if (element.type !== 'text') return elementBounds(element);
  const written = Math.min(element.height, textHeight(element, element.width));
  return elementBounds({ ...element, left: element.left + 10, top: element.top + 10,
    width: element.width - 20, height: Math.max(1, written - 20 - Math.max(5, element.paragraphSpace ?? 5)) });
}

/** Whether something was placed for the box the model wrote for this picture. In another box it would point elsewhere. */
export function isDrawnOn(picture: PPTImageElement, elements: readonly PPTElement[]): boolean {
  return elements.some(element => {
    if (element === picture) return false;
    if (picture.groupId && element.groupId === picture.groupId) return true;
    if (element.type !== 'line') return false;
    try { return intersects(lineBounds(element), elementBounds(picture), GENERATED_SLIDE_LAYOUT.gap); }
    catch { return false; }
  });
}

/** Preserve explicit groups and infer connected nodes from the native line's painted hull. */
function layoutUnits(body: { element: PPTElement; index: number }[]): LayoutUnit[] {
  const bounds = body.map(({ element }) => elementBounds(element));
  const parent = body.map((_, index) => index);
  const root = (index: number): number => parent[index] === index ? index : (parent[index] = root(parent[index]));
  const join = (a: number, b: number) => { parent[root(b)] = root(a); };
  for (let a = 0; a < body.length; a++) for (let b = a + 1; b < body.length; b++) {
    const first = body[a].element, second = body[b].element;
    const isWideCaption = (text: PPTElement, node: PPTElement) =>
      text.type === 'text' && text.width > Math.max(240, node.width * 2);
    if ((first.groupId && first.groupId === second.groupId) ||
      ((first.type === 'line' || second.type === 'line') &&
        !isWideCaption(first, second) && !isWideCaption(second, first) &&
        intersects(bounds[a], bounds[b], GENERATED_SLIDE_LAYOUT.gap))) join(a, b);
  }
  // A separate text label inside a connected shape belongs to that diagram too.
  for (let a = 0; a < body.length; a++) for (let b = 0; b < body.length; b++) {
    if (body[a].element.type === 'shape' && body[b].element.type === 'text' &&
      body[b].element.width <= Math.max(240, body[a].element.width * 2) && intersects(bounds[a], bounds[b])) join(a, b);
  }
  // Short labels immediately beside a node belong to the same diagram even
  // when they do not overlap its painted shape. Joining only touching text
  // used to send an inhibitor label to the next page without its diagram.
  // Do not infer ownership for paragraphs or equally close unrelated nodes.
  for (let labelIndex = 0; labelIndex < body.length; labelIndex++) {
    const label = body[labelIndex].element;
    if (label.type !== 'text' || textLines(label.content).join('').trim().length > 32) continue;
    const labelBox = bounds[labelIndex];
    const neighbours = body.flatMap(({ element }, shapeIndex) => {
      if (element.type !== 'shape') return [];
      // A short sentence can still be a full-width caption or paragraph. Its
      // wide box is not a node label merely because it passes near a small
      // shape. Keep it independently reflowable instead of pulling it into
      // the indivisible diagram and rejecting otherwise readable content.
      if (label.width > Math.max(240, element.width * 2)) return [];
      const shapeBox = bounds[shapeIndex];
      const horizontalGap = Math.max(0, labelBox.left - shapeBox.right, shapeBox.left - labelBox.right);
      const verticalGap = Math.max(0, labelBox.top - shapeBox.bottom, shapeBox.top - labelBox.bottom);
      const xOverlap = Math.min(labelBox.right, shapeBox.right) - Math.max(labelBox.left, shapeBox.left);
      const yOverlap = Math.min(labelBox.bottom, shapeBox.bottom) - Math.max(labelBox.top, shapeBox.top);
      const adjacent = (horizontalGap <= 32 && yOverlap >= Math.min(labelBox.bottom - labelBox.top, element.height) * 0.5) ||
        (verticalGap <= 24 && xOverlap >= Math.min(label.width, element.width) * 0.5);
      return adjacent ? [{ shapeIndex, distance: horizontalGap + verticalGap }] : [];
    }).sort((a, b) => a.distance - b.distance);
    const nearest = neighbours[0];
    if (nearest && (!neighbours[1] || nearest.distance < neighbours[1].distance ||
      root(nearest.shapeIndex) === root(neighbours[1].shapeIndex))) join(labelIndex, nearest.shapeIndex);
  }
  const groups = new Map<number, number[]>();
  body.forEach((_, index) => { const key = root(index); groups.set(key, [...(groups.get(key) ?? []), index]); });
  return [...groups.values()].map((indices) => ({
    elements: indices.map((index) => body[index]).sort((a, b) => a.index - b.index).map(({ element }) => element),
    atomic: indices.length > 1 || indices.some((index) => ['line', 'shape'].includes(body[index].element.type)),
    index: Math.min(...indices.map((index) => body[index].index)), bounds: unionBounds(indices.map((index) => bounds[index])),
  })).sort((a, b) => a.bounds.top - b.bounds.top || a.bounds.left - b.bounds.left || a.index - b.index);
}

/** Keep connector geometry; enlarge only label boxes around their existing centre. */
function readableDiagram(unit: LayoutUnit, options: SlideLayoutOptions): PPTElement[] {
  const elements = unit.elements.map((element): PPTElement => {
    if (element.type === 'line') {
      lineBounds(element);
      // Producers historically attach zero rotate/height. Neither is part of
      // the native line schema; start/end already encode its actual direction.
      const copy = { ...element } as PPTLineElement & { rotate?: number; height?: number };
      if (copy.rotate) throw new SlideLayoutError('SLIDE_LAYOUT_UNSUPPORTED', `Line ${element.id} uses rotate; encode its direction in local start/end.`);
      delete copy.rotate; delete copy.height;
      return copy;
    }
    if (element.type === 'text') {
      const readable = readableText(element);
      const neededHeight = textHeight(readable, element.width);
      if (neededHeight > element.height) {
        // A slightly undersized generated label does not need another model
        // call. Preserve its centre and all connectors, and validate the new
        // bounds against neighbouring content below. A containing shape must
        // still contain the entire readable label.
        const expanded = { ...readable, top: element.top - (neededHeight - element.height) / 2,
          height: neededHeight };
        const before = elementBounds(element), after = elementBounds(expanded);
        for (const other of unit.elements) {
          if (other.type !== 'shape') continue;
          const box = elementBounds(other);
          const contained = before.left >= box.left && before.right <= box.right &&
            before.top >= box.top && before.bottom <= box.bottom;
          if (contained && (after.left < box.left || after.right > box.right ||
            after.top < box.top || after.bottom > box.bottom)) {
            throw new SlideLayoutError('SLIDE_LAYOUT_OVERFLOW', `Connected text ${element.id} (${textLines(element.content).join(' / ').slice(0, 180)}) needs height >= ${neededHeight}px inside shape ${other.id}; enlarge the containing shape and separate adjacent content.`);
          }
        }
        return expanded;
      }
      return readable;
    }
    if (element.type === 'shape') {
      if (!Array.isArray(element.viewBox) || element.viewBox.length !== 2 ||
        element.viewBox.some((number) => !Number.isFinite(number) || number <= 0) || typeof element.path !== 'string' || !element.path.trim()) {
        throw new SlideLayoutError('SLIDE_LAYOUT_UNSUPPORTED', `Diagram shape ${element.id} requires a positive viewBox and its native SVG path.`);
      }
      if (element.text?.content) {
        const text = readableText({ ...element, type: 'text', content: element.text.content,
          defaultFontName: element.text.defaultFontName, defaultColor: element.text.defaultColor });
        if (textHeight(text, element.width) > element.height) {
          throw new SlideLayoutError('SLIDE_LAYOUT_OVERFLOW', `Diagram shape ${element.id} needs a larger readable text box.`);
        }
        return { ...element, text: { ...element.text, content: text.content } };
      }
      return element;
    }
    if (element.type === 'image') {
      const intrinsic = dimensionsForImage(element, options), ratio = intrinsic.width / intrinsic.height;
      if (!(Math.abs(element.width / element.height / ratio - 1) <= ROUNDED_BOX)) {
        throw new SlideLayoutError('SLIDE_LAYOUT_UNSUPPORTED', `Connected image ${element.id} (left ${Math.round(element.left)}, top ${Math.round(element.top)}) must retain its intrinsic aspect ratio before connecting a diagram: with width ${Math.round(element.width)} its height is ${(element.width / ratio).toFixed(1)}.`);
      }
      // Inside its box and around the same centre the picture gets its exact proportions, so a line
      // drawn on it still meets the same place.
      const width = Math.min(element.width, element.height * ratio), height = width / ratio;
      return { ...element, width, height, left: element.left + (element.width - width) / 2, top: element.top + (element.height - height) / 2 };
    }
    if (element.type === 'latex') {
      const measured = sized(element, element.width, element.height, options);
      // Expand around the same centre, then run the ordinary overlap checks.
      // Never move a label away from its axis or reduce its font to fit.
      return { ...measured, left: element.left,
        top: element.top - (measured.height - element.height) / 2 };
    }
    if (element.type === 'video' || element.type === 'table' || element.type === 'chart') {
      const measured = sized(element, element.width, element.height, options);
      if (measured.height > element.height) throw new SlideLayoutError('SLIDE_LAYOUT_OVERFLOW', `Connected element ${element.id} needs a larger readable box.`);
      return { ...measured, left: element.left, top: element.top };
    }
    throw new SlideLayoutError('SLIDE_LAYOUT_UNSUPPORTED', `Connected element ${element.id} (${element.type}) requires explicit measurable diagram geometry.`);
  });
  for (let a = 0; a < elements.length; a++) for (let b = a + 1; b < elements.length; b++) {
    const first = elements[a], second = elements[b];
    if ((first.type === 'image' && ['text', 'latex'].includes(second.type)) ||
      (second.type === 'image' && ['text', 'latex'].includes(first.type)) ||
      (['text', 'latex'].includes(first.type) && ['text', 'latex'].includes(second.type))) {
      const picture = first.type === 'image' || second.type === 'image';
      const x = picture ? elementBounds(first) : letterBounds(first), y = picture ? elementBounds(second) : letterBounds(second);
      if (Math.min(x.right, y.right) > Math.max(x.left, y.left) && Math.min(x.bottom, y.bottom) > Math.max(x.top, y.top)) {
        const label = (item: PPTElement) => item.type === 'text'
          ? textLines(item.content).join(' / ').slice(0, 120)
          : item.type === 'latex' ? item.latex.slice(0, 120) : item.type;
        throw new SlideLayoutError('SLIDE_LAYOUT_OVERFLOW', `Connected content ${first.id} (${label(first)}) and ${second.id} (${label(second)}) overlaps; separate these readable boxes. Its diagram was retained.`);
      }
    }
  }
  return elements;
}

/**
 * Give an explicitly grouped vector diagram more room without changing its
 * topology. Every node, connector point and label centre uses one uniform
 * transform; label fonts and wording stay unchanged. Source images and text
 * nodes that a connector attaches to are deliberately ineligible.
 */
function readableDiagramWithRoom(unit: LayoutUnit, options: SlideLayoutOptions,
  availableWidth: number, availableHeight: number): PPTElement[] {
  try { return readableDiagram(unit, options); }
  catch (originalError) {
    if (!(originalError instanceof SlideLayoutError) || originalError.code !== 'SLIDE_LAYOUT_OVERFLOW') throw originalError;
    const groupId = unit.elements[0]?.groupId;
    if (!groupId || unit.elements.some(element => element.groupId !== groupId ||
      !['shape', 'line', 'text', 'latex'].includes(element.type) || ('rotate' in element && element.rotate)) ||
      !unit.elements.some(element => element.type === 'shape') || !unit.elements.some(element => element.type === 'line')) throw originalError;
    const labels = unit.elements.filter(element => element.type === 'text' || element.type === 'latex');
    for (const element of unit.elements) {
      if (element.type !== 'line') continue;
      lineBounds(element);
      for (const point of [element.start, element.end]) {
        const x = element.left + point[0], y = element.top + point[1];
        if (labels.some(label => { const box = elementBounds(label); return x >= box.left && x <= box.right &&
          y >= box.top && y <= box.bottom; })) throw originalError;
      }
    }
    const origin = unit.bounds;
    for (const scale of [1.15, 1.35, 1.6, 1.9, 2.2]) {
      const elements = unit.elements.map((element): PPTElement => {
        const left = origin.left + (element.left - origin.left) * scale;
        const top = origin.top + (element.top - origin.top) * scale;
        if (element.type === 'line') {
          const point = (value: [number, number]): [number, number] => [value[0] * scale, value[1] * scale];
          return { ...element, left, top, start: point(element.start), end: point(element.end),
            ...(element.broken ? { broken: point(element.broken) } : {}),
            ...(element.broken2 ? { broken2: point(element.broken2) } : {}),
            ...(element.curve ? { curve: point(element.curve) } : {}),
            ...(element.cubic ? { cubic: element.cubic.map(point) as [[number, number], [number, number]] } : {}) };
        }
        if (element.type === 'shape') return { ...element, left, top,
          width: element.width * scale, height: element.height * scale };
        // Keep the full original label box at its transformed centre. Unlike
        // scaling the box itself, this creates spacing between fixed-size text.
        return { ...element, left: left + element.width * (scale - 1) / 2,
          top: top + element.height * (scale - 1) / 2 };
      });
      try {
        const readable = readableDiagram({ ...unit, elements }, options);
        const bounds = unionBounds(readable.map(elementBounds));
        if (bounds.right - bounds.left <= availableWidth && bounds.bottom - bounds.top <= availableHeight) return readable;
      } catch (error) { if (!(error instanceof SlideLayoutError)) throw error; }
    }
    throw originalError;
  }
}

/** A complete run of independent paragraphs can read down two columns. */
function compactColumnRun(units: LayoutUnit[], start: number, width: number, height: number,
  options: LayoutOptions): { columns: LaidOutElement[][]; consumed: number } | undefined {
  const gap = GENERATED_SLIDE_LAYOUT.gap;
  const run: PPTElement[] = [];
  for (let index = start; index < units.length; index++) {
    const unit = units[index];
    if (unit.atomic || !['text', 'latex'].includes(unit.elements[0].type)) break;
    run.push(unit.elements[0]);
  }
  if (run.length < 3) return undefined;
  try {
    const halfWidth = (width - gap) / 2;
    const narrow = run.map(element => sized(element, halfWidth, height, options));
    const wide = run.map(element => sized(element, width, height, options));
    // A lower bound over every one/two-element row arrangement. Only change
    // reading layout when rows cannot fit this complete run on one page.
    const rowHeight = [0];
    for (let count = 1; count <= run.length; count++) {
      rowHeight[count] = rowHeight[count - 1] + wide[count - 1].height + (count > 1 ? gap : 0);
      if (count > 1) rowHeight[count] = Math.min(rowHeight[count], rowHeight[count - 2] +
        Math.max(narrow[count - 2].height, narrow[count - 1].height) + (count > 2 ? gap : 0));
    }
    if (rowHeight[run.length] <= height) return undefined;
    const prefix = [0];
    for (const element of narrow) prefix.push(prefix[prefix.length - 1] + element.height + gap);
    let split = -1, bestHeight = Infinity;
    for (let index = 1; index < narrow.length; index++) {
      const columnHeight = Math.max(prefix[index] - gap, prefix[narrow.length] - prefix[index] - gap);
      if (columnHeight <= height && columnHeight < bestHeight) { split = index; bestHeight = columnHeight; }
    }
    if (split < 0) return undefined;
    return { columns: [narrow.slice(0, split), narrow.slice(split)], consumed: run.length };
  } catch (error) { if (!(error instanceof SlideLayoutError)) throw error; return undefined; }
}

/**
 * One picture with the paragraphs around it, side by side or stacked, whichever shows the picture larger.
 * On a page of its own a picture sends the learner back and forth between it and its explanation.
 * Returns the longest run from `start` that fits, placed from the left margin and `top` downwards.
 */
function pictureWithText(units: LayoutUnit[], start: number, width: number, top: number, height: number, step: number,
  options: LayoutOptions): { elements: PPTElement[]; height: number; consumed: number } | undefined {
  const { gap, margin } = GENERATED_SLIDE_LAYOUT;
  let at = -1, end = start;
  for (; end < units.length && !units[end].atomic; end++) {
    const { type } = units[end].elements[0];
    if (type === 'image') { if (at >= 0) break; at = end; }
    else if (type !== 'text' && type !== 'latex' && type !== 'table') break;
  }
  if (at < 0) return undefined;
  const picture = units[at].elements[0] as PPTImageElement;
  const { width: pixels, height: rows } = dimensionsForImage(picture, options);
  const ratio = pixels / rows, widest = Math.max(320, picture.width, pixels);
  const side = picture.left + picture.width / 2 < GENERATED_SLIDE_LAYOUT.width / 2 ? 'left' : 'right';
  // A line set directly under the picture and no wider than it is its caption and stays there.
  const authored = units.slice(start, end).map(unit => unit.elements[0]).find((element): element is PPTTextElement =>
    element.type === 'text' && textLines(element.content).join('').trim().length <= 60 &&
    element.left >= picture.left - gap && element.left + element.width <= picture.left + picture.width + gap &&
    element.top >= picture.top + picture.height - gap && element.top <= picture.top + picture.height + 3 * gap);
  const place = (last: number, share?: number) => {
    const run = units.slice(start, last).map(unit => unit.elements[0]);
    const caption = authored && run.includes(authored) ? authored : undefined;
    const texts = run.filter(element => element !== picture && element !== caption);
    if (!texts.length) return undefined;
    try {
      const tall = (elements: PPTElement[], columnWidth: number) => elements.map(element => sized(element, columnWidth, height, options));
      const total = (elements: PPTElement[]) => elements.reduce((sum, element, index) => sum + (element as { height: number }).height + (index ? step : 0), 0);
      const stacked = share === undefined;
      const full = stacked ? tall(texts, width) : [];
      const room = stacked ? height - total(full) - step : height;
      const column = stacked ? width : (width - gap) * share;
      let pictureWidth = Math.min(column, widest, room * ratio);
      let note: LaidOutElement | undefined;
      if (caption) {
        [note] = tall([caption], Math.max(320, pictureWidth));
        pictureWidth = Math.min(pictureWidth, (room - note.height) * ratio);
      }
      const pictureHeight = pictureWidth / ratio;
      if (plotOf(picture) ? pictureWidth < 400 : pictureWidth < (options.picture ?? 320) && pictureHeight < 300) return undefined;
      const block = Math.max(pictureWidth, note?.width ?? 0);
      const image = { ...picture, width: pictureWidth, height: pictureHeight, fixedRatio: true };
      if (stacked) {
        let cursor = top;
        const elements = run.flatMap((element): PPTElement[] => {
          if (element === caption) return [];
          if (element === picture) {
            const placed: PPTElement[] = [{ ...image, left: margin + (width - pictureWidth) / 2, top: cursor }];
            cursor += pictureHeight;
            if (note) { placed.push({ ...note, left: margin + (width - note.width) / 2, top: cursor }); cursor += note.height; }
            cursor += step;
            return placed;
          }
          const text = full[texts.indexOf(element)];
          cursor += text.height + step;
          return [{ ...text, left: margin, top: cursor - text.height - step }];
        });
        return { elements, height: cursor - step - top, area: pictureWidth * pictureHeight };
      }
      // A table in a narrow column breaks its cells into single words.
      if (texts.some(element => element.type === 'table') && width - gap - block < 400) return undefined;
      const narrow = tall(texts, width - gap - block);
      if (total(narrow) > height) return undefined;
      const pictureLeft = side === 'left' ? margin : margin + width - block, textLeft = side === 'left' ? margin + block + gap : margin;
      let cursor = top;
      const placed = new Map(narrow.map((element, index) => {
        cursor += element.height + step;
        return [texts[index], [{ ...element, left: textLeft, top: cursor - element.height - step }] as PPTElement[]];
      }));
      placed.set(picture, [{ ...image, left: pictureLeft + (block - pictureWidth) / 2, top }]);
      if (caption && note) placed.set(caption, [{ ...note, left: pictureLeft + (block - note.width) / 2, top: top + pictureHeight }]);
      return { elements: run.flatMap(element => placed.get(element)!), height: Math.max(total(narrow), pictureHeight + (note?.height ?? 0)),
        area: pictureWidth * pictureHeight };
    } catch (error) { if (!(error instanceof SlideLayoutError)) throw error; return undefined; }
  };
  for (; end > at; end--) {
    const fitting = [undefined, 0.6, 0.55, 0.5, 0.45, 0.4, 0.36].map(share => place(end, share)).filter(found => found !== undefined);
    const best = fitting.sort((a, b) => b.area - a.area)[0];
    if (best) return { elements: best.elements, height: best.height, consumed: end - start };
  }
  return undefined;
}

/** Neighbours that a model placed by estimate may overlap by this much and still count as separate: two text boxes keep 10 px free at each edge. */
const TOUCH = 20;
/** Parts of a page that stand below each other; within one, columns side by side that are each read downwards. */
interface Band { rows: LayoutUnit[][][]; lefts: number[]; rights: number[] }

/** The arrangement a page was written in, independent of how well its boxes were measured. */
function readingBands(units: LayoutUnit[]): Band[] {
  const rows: LayoutUnit[][] = [];
  let lowest = -Infinity;
  for (const unit of units) {
    if (!rows.length || unit.bounds.top >= lowest - TOUCH) { rows.push([]); lowest = -Infinity; }
    rows[rows.length - 1].push(unit);
    lowest = Math.max(lowest, unit.bounds.bottom);
  }
  const bands: Band[] = [];
  for (const row of rows) {
    const columns: LayoutUnit[][] = [];
    let right = -Infinity;
    for (const unit of [...row].sort((a, b) => a.bounds.left - b.bounds.left || a.bounds.top - b.bounds.top)) {
      if (!columns.length || unit.bounds.left >= right - TOUCH) columns.push([]);
      columns[columns.length - 1].push(unit);
      right = Math.max(right, unit.bounds.right);
    }
    for (const column of columns) column.sort((a, b) => a.bounds.top - b.bounds.top || a.bounds.left - b.bounds.left || a.index - b.index);
    const band: Band = { rows: [columns], lefts: columns.map(column => Math.min(...column.map(unit => unit.bounds.left))),
      rights: columns.map(column => Math.max(...column.map(unit => unit.bounds.right))) };
    const previous = bands[bands.length - 1];
    /** The column of `wide` in which the only column of `narrow` stands. */
    const home = (narrow: Band, wide: Band) => narrow.lefts.length > 1 || wide.lefts.length < 2 ? -1
      : wide.lefts.findIndex((left, index) => narrow.lefts[0] >= left - TOUCH && narrow.rights[0] <= wide.rights[index] + TOUCH);
    const inColumn = (narrow: Band, wide: Band, index: number) => narrow.rows.map(([only]) => wide.lefts.map((_, column) => column === index ? only : []));
    if (previous) {
      const same = previous.lefts.length > 1 && previous.lefts.length === band.lefts.length && band.lefts.slice(1).every((left, index) =>
        Math.max(previous.rights[index], band.rights[index]) <= Math.min(previous.lefts[index + 1], left) + TOUCH);
      const below = home(band, previous), above = home(previous, band);
      if (same || below >= 0 || above >= 0) {
        const wide = above >= 0 ? band : previous;
        bands[bands.length - 1] = { rows: same ? [...previous.rows, ...band.rows]
          : below >= 0 ? [...previous.rows, ...inColumn(band, previous, below)] : [...inColumn(previous, band, above), ...band.rows],
        lefts: same ? wide.lefts.map((left, index) => Math.min(left, band.lefts[index])) : wide.lefts,
        rights: same ? wide.rights.map((end, index) => Math.max(end, band.rights[index])) : wide.rights };
        continue;
      }
    }
    bands.push(band);
  }
  return bands;
}

const unitsOf = (band: Band) => band.lefts.flatMap((_, column) => band.rows.flatMap(row => row[column]));
const alone = (unit: LayoutUnit): Band => ({ rows: [[[unit]]], lefts: [unit.bounds.left], rights: [unit.bounds.right] });
const isPicture = (unit: LayoutUnit) => !unit.atomic && unit.elements[0].type === 'image';
/** One short line in bold: it belongs to what follows. */
function isHeading(unit: LayoutUnit): boolean {
  const element = unit.elements[0];
  if (unit.atomic || element.type !== 'text') return false;
  const lines = textLines(element.content).map(line => line.trim()).filter(Boolean);
  const heavy = Array.from(element.content.matchAll(/<(strong|b)\b[^>]*>([\s\S]*?)<\/\1>/gi), match => textLines(match[2]).join('')).join('');
  return lines.length === 1 && lines[0].length <= 40 && heavy.trim().length >= lines[0].length - 1;
}

/** The units of a column line by line: short texts and formulas that were written side by side share a line. */
function writtenLines(column: LayoutUnit[]): LayoutUnit[][] {
  const plain = (unit: LayoutUnit) => !unit.atomic && ['text', 'latex'].includes(unit.elements[0].type);
  const beside = ({ bounds: a }: LayoutUnit, { bounds: b }: LayoutUnit) => (a.right <= b.left + TOUCH || b.right <= a.left + TOUCH) &&
    Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top) > Math.min(a.bottom - a.top, b.bottom - b.top) / 2;
  const lines: LayoutUnit[][] = [];
  for (const unit of column) {
    const line = lines[lines.length - 1];
    if (line && plain(unit) && line.every(other => plain(other) && beside(other, unit))) line.push(unit);
    else lines.push([unit]);
  }
  return lines.map(line => line.sort((a, b) => a.bounds.left - b.bounds.left));
}

/**
 * One page in the arrangement it was written in: bands below each other, columns side by side, every box as
 * high as its content. Undefined when that needs more height than there is.
 */
function arrange(bands: Band[], top: number, height: number, options: LayoutOptions): { elements: PPTElement[]; height: number } | undefined {
  const { width: page, margin, gap } = GENERATED_SLIDE_LAYOUT;
  const usable = page - 2 * margin;
  const high = (elements: PPTElement[]) => { const bounds = unionBounds(elements.map(elementBounds)); return bounds.bottom - Math.min(0, bounds.top); };
  /** Short parts of a column that were written side by side, each as wide as it was meant to be; undefined where one of them needs the whole width. */
  const sideBySide = (line: LayoutUnit[], width: number): PPTElement[] | undefined => {
    const inner = width - gap * (line.length - 1), sum = line.reduce((total, { bounds }) => total + bounds.right - bounds.left, 0);
    let left = 0;
    try {
      const cells = line.map(({ elements: [element], bounds }) => {
        const wide = inner * (bounds.right - bounds.left) / sum, cell = { ...sized(element, wide, height, options), left, top: 0 };
        left += wide + gap;
        return cell;
      });
      const tallest = Math.max(...cells.map(cell => cell.height));
      return cells.map(cell => ({ ...cell, top: (tallest - cell.height) / 2 }));
    } catch (error) { if (!(error instanceof SlideLayoutError)) throw error; return undefined; }
  };
  /** Units below each other in a column; a picture takes what the rest leaves. */
  const stack = (column: LayoutUnit[], width: number, room: number, step: number): { elements: PPTElement[]; height: number; area: number } | undefined => {
    const joined = new Map<LayoutUnit, PPTElement[]>();
    const units = writtenLines(column).flatMap(line => {
      const placed = line.length > 1 ? sideBySide(line, width) : undefined;
      if (!placed || high(placed) > line.reduce((sum, unit) => sum + sized(unit.elements[0], width, height, options).height, step * (line.length - 1))) return line;
      joined.set(line[0], placed);
      return [line[0]];
    });
    const pictures = units.filter(isPicture);
    const rest = new Map(units.filter(unit => !isPicture(unit)).map(unit => {
      const placed = joined.get(unit);
      if (placed) return [unit, placed] as const;
      if (!unit.atomic) {
        if (unit.elements[0].type === 'table' && width < 400) throw new SlideLayoutError('SLIDE_LAYOUT_OVERFLOW', 'A table needs a wider column.');
        return [unit, [{ ...sized(unit.elements[0], width, height, options), left: 0, top: 0 }] as PPTElement[]] as const;
      }
      const drawn = readableDiagramWithRoom(unit, options, width, height), bounds = unionBounds(drawn.map(elementBounds));
      if (bounds.right - bounds.left > width) throw new SlideLayoutError('SLIDE_LAYOUT_OVERFLOW', 'A diagram needs a wider column.');
      const dx = (width - bounds.right + bounds.left) / 2 - bounds.left;
      return [unit, drawn.map(element => ({ ...element, left: element.left + dx, top: element.top - bounds.top }))] as const;
    }));
    const taken = [...rest.values()].reduce((sum, elements) => sum + high(elements), 0) + step * Math.max(0, units.length - 1);
    if (taken > room) return undefined;
    let cursor = 0, area = 0;
    const elements: PPTElement[] = [];
    for (const [index, unit] of units.entries()) {
      if (index) cursor += step;
      let placed = rest.get(unit);
      if (!placed) {
        const picture = unit.elements[0] as PPTImageElement;
        const { width: pixels, height: lines } = dimensionsForImage(picture, options);
        const share = (room - taken) / pictures.length;
        let wide = Math.min(width, Math.max(320, picture.width, pixels), share * pixels / lines), tall = wide * lines / pixels;
        if (plotOf(picture)) {
          // A plot is drawn for its place, so it may take the shape of the room it gets.
          wide = Math.min(width, Math.max(picture.width, 620));
          tall = Math.min(share, wide / 1.25, 400);
          if (wide < 400 || tall < 260) return undefined;
        } else if (wide < (options.picture ?? 320) && tall < 300) return undefined;
        area += wide * tall;
        placed = [{ ...picture, width: wide, height: tall, fixedRatio: true, left: (width - wide) / 2, top: 0 }];
      }
      elements.push(...placed.map(element => ({ ...element, top: element.top + cursor })));
      cursor += high(placed);
    }
    return { elements, height: cursor, area };
  };
  const shift = (elements: PPTElement[], left: number, down: number) => elements.map(element => ({ ...element, left: element.left + left, top: element.top + down }));
  /** One band in the height it needs, or with a picture at most in `room`. */
  const place = (band: Band, room: number, step: number, aligned: boolean, freely: boolean) => {
    const count = band.lefts.length, gutter = gap * 1.5, inner = usable - gutter * (count - 1);
    const authored = band.lefts.map((left, index) => Math.max(1, band.rights[index] - left));
    const sum = authored.reduce((a, b) => a + b, 0);
    const illustrated = band.lefts.map((_, column) => band.rows.some(row => row[column].some(isPicture)));
    const shares = count === 2 && (freely || illustrated.some(Boolean))
      ? [authored[0] / sum, 0.5, 0.45, 0.55, 0.4, 0.6, 0.36, 0.64].map(first => [first, 1 - first]) : [authored.map(value => value / sum)];
    let best: { elements: PPTElement[]; height: number; area: number } | undefined;
    for (const share of shares) {
      try {
        const widths = share.map(part => inner * part), lefts = widths.map((_, index) => margin + widths.slice(0, index).reduce((a, b) => a + b + gutter, 0));
        let cursor = 0, area = 0, fits = true;
        const elements: PPTElement[] = [];
        // Rows stay in line with each other where there is room for it; otherwise each column runs on its own.
        const rows = aligned && !illustrated.some(Boolean) ? band.rows : [band.lefts.map((_, column) => band.rows.flatMap(row => row[column]))];
        for (const [index, row] of rows.entries()) {
          if (index) cursor += step;
          const cells = row.map((units, column) => units.length ? stack(units, widths[column], room, step) : { elements: [], height: 0, area: 0 });
          if (cells.some(cell => !cell)) { fits = false; break; }
          for (const [column, cell] of cells.entries()) { elements.push(...shift(cell!.elements, lefts[column], cursor)); area += cell!.area; }
          cursor += Math.max(...cells.map(cell => cell!.height));
        }
        if (!fits || cursor > room) continue;
        // The largest picture wins, then the lowest band; the proportions of the page itself are tried first.
        if (!best || area > best.area * 1.05 || (area >= best.area * 0.95 && cursor < best.height - 20)) best = { elements, height: cursor, area };
      } catch (error) { if (!(error instanceof SlideLayoutError)) throw error; }
    }
    return best;
  };
  for (const freely of [false, true]) for (const step of [gap, gap * 0.6, gap * 0.25, 0]) for (const aligned of [true, false]) {
    const pictured = bands.map(band => unitsOf(band).some(isPicture));
    const parts = bands.map((band, index) => pictured[index] ? undefined : place(band, height, step, aligned, freely));
    if (parts.some((part, index) => !part && !pictured[index])) continue;
    const taken = parts.reduce((sum, part) => sum + (part?.height ?? 0), 0) + step * (bands.length - 1);
    const share = (height - taken) / Math.max(1, pictured.filter(Boolean).length);
    if (share < 0) continue;
    const all = bands.map((band, index) => parts[index] ?? place(band, share, step, aligned, freely));
    if (all.some(part => !part)) continue;
    let cursor = top;
    return { elements: all.flatMap(part => { cursor += part!.height + step; return shift(part!.elements, 0, cursor - part!.height - step); }),
      height: cursor - step - top };
  }
  return undefined;
}

/** Several pages in the written arrangement; undefined where a picture with its text needs the flowing one. */
function arrangePages(bands: Band[], top: number, height: number, options: LayoutOptions): PPTElement[][] | undefined {
  const sticks = (band: Band) => unitsOf(band).every(isHeading);
  const pages: { bands: Band[]; elements: PPTElement[]; height: number }[] = [];
  let rest = bands;
  while (rest.length) {
    let count = rest.length, placed: { elements: PPTElement[]; height: number } | undefined;
    for (; count; count--) {
      if (count < rest.length && sticks(rest[count - 1])) continue;
      placed = arrange(rest.slice(0, count), top, height, options);
      if (placed) break;
    }
    if (placed) { pages.push({ bands: rest.slice(0, count), ...placed }); rest = rest.slice(count); continue; }
    const [first, ...more] = rest;
    if (unitsOf(first).some(isPicture) || unitsOf(first).length < 2) return undefined;
    rest = [...unitsOf(first).map(alone), ...more];
  }
  // Two well filled pages instead of a full one and one with a single line.
  const last = pages[pages.length - 1], before = pages[pages.length - 2];
  if (before && last.height < height * 0.5) {
    const both = [...before.bands, ...last.bands];
    let best = Math.max(before.height, last.height);
    for (let split = 1; split < both.length; split++) {
      if (sticks(both[split - 1])) continue;
      const one = arrange(both.slice(0, split), top, height, options), two = arrange(both.slice(split), top, height, options);
      if (!one || !two || Math.max(one.height, two.height) >= best) continue;
      best = Math.max(one.height, two.height);
      pages.splice(-2, 2, { bands: both.slice(0, split), ...one }, { bands: both.slice(split), ...two });
    }
  }
  return pages.map(page => page.elements);
}

/**
 * Reflow generated educational blocks, keeping every body element exactly once.
 * Header copies are the only duplicated content. Imported/designed slides do not
 * call this producer helper. An indivisible oversized block fails explicitly.
 *
 * A page keeps the arrangement it was written in as long as its content can be read there. What is a
 * little too much gets smaller distances and letters before it gets a second page: a page with one
 * left-over line tears an explanation apart and makes the narration say things twice.
 */
export function layoutGeneratedSlidePages(content: GeneratedSlideContent, options: SlideLayoutOptions = {}): GeneratedSlideContent[] {
  const pages = layOut(content, options);
  const corner = pages.length > 1 ? besideTitle(content.elements) : undefined;
  if (!corner) return pages;
  try {
    const compact = layOut(content, options, corner);
    return compact.length < pages.length ? compact : pages;
  } catch (error) { if (!(error instanceof SlideLayoutError)) throw error; return pages; }
}

function titleOf(elements: PPTElement[]): number {
  return elements.findIndex((element) => element.type === 'text' && element.top <= 130 &&
    maximumFont(element.content) >= 28 && !elements.some((other) => other !== element &&
      ((element.groupId && element.groupId === other.groupId) ||
        (other.type === 'line' && intersects(elementBounds(element), lineBounds(other), GENERATED_SLIDE_LAYOUT.gap)))));
}

/** The one formula or short text that was written to the right of the title. Set below it, it needs a line of the page for itself. */
function besideTitle(elements: PPTElement[]): PPTElement | undefined {
  const title = elements[titleOf(elements)];
  if (!title) return undefined;
  const { right, top, bottom } = elementBounds(title);
  const found = elements.filter(element => {
    if (element === title || !['text', 'latex'].includes(element.type) || element.groupId) return false;
    const bounds = elementBounds(element), middle = (bounds.top + bounds.bottom) / 2;
    return bounds.left >= right - TOUCH && middle > top && middle < bottom;
  });
  return found.length === 1 ? found[0] : undefined;
}

/** The width at which a text still has as few lines as across the whole page. */
function leastWidth(element: PPTTextElement, usable: number): number {
  const readable = readableText(element), height = textHeight(readable, usable);
  let width = usable / 3;
  while (width < usable && textHeight(readable, width) > height) width += 10;
  return Math.min(width, usable);
}

/** In the largest letters that its place beside the title allows. */
function besideAt(element: PPTElement, width: number, height: number, options: SlideLayoutOptions): LaidOutElement {
  for (const letters of LETTER_SIZES) {
    try { return sized(structuredClone(element), width, height, { ...options, letters }); }
    catch (error) { if (!(error instanceof SlideLayoutError) || letters === LETTER_SIZES[LETTER_SIZES.length - 1]) throw error; }
  }
  throw new SlideLayoutError('SLIDE_LAYOUT_OVERFLOW', `Element ${element.id} does not fit beside the title.`);
}

/** `corner` stays beside the title of the first page; everything else is the body. */
function layOut(content: GeneratedSlideContent, options: SlideLayoutOptions, corner?: PPTElement): GeneratedSlideContent[] {
  const { width, height, margin, edge, gap } = GENERATED_SLIDE_LAYOUT;
  const usableWidth = width - 2 * margin;
  const bottom = height - edge;
  const originals = structuredClone(corner ? content.elements.filter(element => element !== corner) : content.elements);
  const titleIndex = titleOf(originals);
  const titleWidth = corner ? leastWidth(originals[titleIndex] as PPTTextElement, usableWidth) : usableWidth, cornerWidth = usableWidth - titleWidth - gap;
  const title = titleIndex >= 0 ? sized(originals[titleIndex], titleWidth, bottom - edge, options) : undefined;
  const beside = corner && besideAt(corner, cornerWidth, bottom - edge, options);
  const head = Math.max(title?.height ?? 0, beside?.height ?? 0);
  // The title's own box already ends with free space.
  const bodyTop = title ? edge + head + gap / 4 : edge;
  const bodyHeight = bottom - bodyTop;
  if (bodyHeight <= 0) throw new SlideLayoutError('SLIDE_LAYOUT_OVERFLOW', 'Slide title does not fit at a readable size.');
  const body = originals.map((element, index) => ({ element, index }))
    .filter(({ index }) => index !== titleIndex)
    .sort((a, b) => a.element.top - b.element.top || a.element.left - b.element.left || a.index - b.index);
  const units = layoutUnits(body);
  const titled = (pages: PPTElement[][]) => pages.map((elements, index): GeneratedSlideContent => ({ ...content, continuationSlides: undefined, elements: [
    ...(title ? [{ ...structuredClone(title), left: margin, top: edge, id: index ? `${title.id}_continued_${index + 1}` : title.id }] : []),
    ...(beside && !index ? [{ ...beside, left: width - margin - cornerWidth, top: edge + (head - beside.height) / 2 }] : []),
    ...elements.map(element => plotOf(element) ? plotAt(element as PlottedImage) : element)] }));
  if (!units.length) return titled([[]]);
  // Keep a legible, nonoverlapping authored arrangement. Flattening an already
  // valid two-column slide into full-width rows creates artificial continuation
  // pages. The same measurements and diagram checks still apply; this is never
  // a shrink-to-fit or content-dropping escape hatch.
  try {
    const authoredUnits = units.map(unit => {
      const elements = unit.atomic ? readableDiagram(unit, options)
        : [sized(unit.elements[0], unit.elements[0].width, bodyHeight, options)];
      return { elements, bounds: unionBounds(elements.map(elementBounds)) };
    });
    const authoredBounds = authoredUnits.map(unit => unit.bounds);
    const authoredFits = authoredBounds.every(box => box.left >= margin && box.right <= width - margin &&
      box.top >= bodyTop && box.bottom <= bottom) && authoredBounds.every((box, index) =>
      authoredBounds.slice(index + 1).every(other => !intersects(box, other, 1)));
    if (authoredFits) return titled([authoredUnits.flatMap(unit => unit.elements)]);
  } catch (error) {
    if (!(error instanceof SlideLayoutError)) throw error;
    // A narrow original box can still fit in the full-width reflow below.
    // Truly indivisible diagrams fail the same checks there, with diagnostics.
  }
  const bands = readingBands(units);
  const columns = bands.some(band => band.lefts.length > 1), pictures = units.some(isPicture);
  // A picture finds its text by the order of their positions, columns of text are read one after the other.
  const ordered = bands.flatMap(band => unitsOf(band).some(isPicture) ? units.filter(unit => unitsOf(band).includes(unit)) : unitsOf(band));
  let failure: unknown;
  const attempt = <T>(action: () => T): T | undefined => {
    try { return action(); } catch (error) {
      if (!(error instanceof SlideLayoutError)) throw error;
      failure ??= error;
      return undefined;
    }
  };
  const flowing = (choice: LayoutOptions) => [gap, gap / 2].map(step => attempt(() => flowPages(ordered, step, bodyTop, bodyHeight, choice)))
    .filter(pages => pages !== undefined).sort((a, b) => a.length - b.length)[0];
  const arranged = (choice: LayoutOptions) => {
    const page = attempt(() => arrange(bands, bodyTop, bodyHeight, choice));
    return page && [page.elements];
  };
  const choices = (pictures ? PICTURE_WIDTHS : PICTURE_WIDTHS.slice(1)).flatMap(picture => LETTER_SIZES.map((letters): LayoutOptions => ({ ...options, letters, picture })));
  for (const choice of choices) {
    // Side by side as written; blocks below each other may also pair up in two columns.
    for (const way of columns ? (pictures ? [arranged, flowing] : [arranged]) : [flowing, arranged]) {
      const pages = way(choice);
      if (pages?.length === 1) return titled(pages);
    }
  }
  const several = choices.flatMap(choice => [attempt(() => arrangePages(bands, bodyTop, bodyHeight, choice)), flowing(choice)])
    .filter(pages => pages !== undefined);
  if (!several.length) throw failure;
  return titled(several.reduce((best, pages) => pages.length < best.length ? pages : best));
}

/** Blocks in reading order, row by row, short ones in pairs; as many pages as they need. */
function flowPages(units: LayoutUnit[], gap: number, bodyTop: number, bodyHeight: number, options: LayoutOptions): PPTElement[][] {
  const { width, margin, gap: gutter } = GENERATED_SLIDE_LAYOUT;
  const usableWidth = width - 2 * margin, bottom = bodyTop + bodyHeight;
  const pages: PPTElement[][] = [];
  let page: PPTElement[];
  let cursor: number;
  const startPage = () => {
    page = [];
    pages.push(page);
    cursor = bodyTop;
  };
  startPage();
  for (let index = 0; index < units.length; index++) {
    const unit = units[index];
    if (unit.atomic) {
      const elements = readableDiagramWithRoom(unit, options, usableWidth, bodyHeight);
      const bounds = unionBounds(elements.map(elementBounds));
      const rowWidth = bounds.right - bounds.left, rowHeight = bounds.bottom - bounds.top;
      if (rowWidth > usableWidth || rowHeight > bodyHeight) {
        throw new SlideLayoutError('SLIDE_LAYOUT_OVERFLOW', `Connected diagram ${elements.map((element) => element.id).join(', ')} cannot fit at its authored readable size; split the diagram explicitly.`);
      }
      if (cursor! + rowHeight > bottom + 0.01) startPage();
      const dx = margin + (usableWidth - rowWidth) / 2 - bounds.left, dy = cursor! - bounds.top;
      page!.push(...elements.map((element) => ({ ...element, left: element.left + dx, top: element.top + dy })));
      cursor! += rowHeight + gap;
      continue;
    }
    const current = unit.elements[0];
    const beside = pictureWithText(units, index, usableWidth, cursor!, bottom - cursor!, gap, options);
    const fresh = cursor! > bodyTop && [current, units[index + 1]?.elements[0]].some(element => element?.type === 'image')
      ? pictureWithText(units, index, usableWidth, bodyTop, bodyHeight, gap, options) : undefined;
    // On the rest of a page only when nothing of the run is left behind by that.
    const placed = beside && (!fresh || beside.consumed >= fresh.consumed) ? beside : fresh;
    if (placed) {
      if (placed === fresh) startPage();
      page!.push(...placed.elements);
      cursor! += placed.height + gap;
      index += placed.consumed - 1;
      continue;
    }
    // Before making a new page, try placing the entire remaining prose run in
    // two vertical columns. Preserve contiguous reading order and every block;
    // never split a paragraph, cross a diagram/table, or leave a short tail.
    if (cursor! > bodyTop && cursor! + sized(current, usableWidth, bodyHeight, options).height > bottom + 0.01) {
      const compact = compactColumnRun(units, index, usableWidth, bodyHeight, options);
      if (compact) {
        startPage();
        const halfWidth = (usableWidth - gutter) / 2;
        let lastBottom = bodyTop;
        for (const [column, elements] of compact.columns.entries()) {
          let top = bodyTop;
          for (const element of elements) {
            page!.push({ ...element, left: margin + column * (halfWidth + gutter), top });
            top += element.height + gap;
          }
          lastBottom = Math.max(lastBottom, top);
        }
        cursor! = lastBottom;
        index += compact.consumed - 1;
        continue;
      }
    }
    const nextUnit = units[index + 1];
    const next = nextUnit && !nextUnit.atomic ? nextUnit.elements[0] : undefined;
    // A heading at the end of a page says nothing there.
    if (next && next.type !== 'image' && cursor! > bodyTop && isHeading(unit) && cursor! + sized(current, usableWidth, bodyHeight, options).height + gap +
      sized(next, usableWidth, bodyHeight, options).height > bottom + 0.01) startPage();
    // Preserve an authored two-column row when two short content boxes shared
    // its vertical position. A picture that is still here has no text beside it.
    const authoredPair = next && ['text', 'latex'].includes(current.type) && ['text', 'latex'].includes(next.type) &&
      Math.abs(current.top - next.top) < 8 && current.width <= usableWidth / 2 && next.width <= usableWidth / 2 &&
      next.left >= current.left + current.width;
    let paired = Boolean(authoredPair);
    let rowWidth = paired ? (usableWidth - gutter) / 2 : usableWidth;
    let row = [sized(current, rowWidth, bodyHeight, options)];
    if (paired) row.push(sized(next!, rowWidth, bodyHeight, options));
    // Adjacent short explanations/formulas need not each consume a whole row.
    // Measure both at the same readable font before choosing two columns. Keep
    // their left-to-right order, exact wording, formula and IDs. Tall paragraphs,
    // figures, tables and connected diagrams retain their own full-width rows.
    if (!paired && next && !isHeading(nextUnit) && ['text', 'latex'].includes(current.type) && ['text', 'latex'].includes(next.type)) {
      try {
        const halfWidth = (usableWidth - gutter) / 2;
        const columns = [sized(current, halfWidth, bodyHeight, options), sized(next, halfWidth, bodyHeight, options)];
        const columnHeight = Math.max(...columns.map(element => element.height));
        const stackedHeight = row[0].height + gap + sized(next, usableWidth, bodyHeight, options).height;
        if (columnHeight <= Math.min(180, bodyHeight) && columnHeight + gap <= stackedHeight &&
          // Do not move a fitting current block off a nearly full page merely
          // because the next block is taller; that would add a needless break.
          (cursor! + columnHeight <= bottom + 0.01 || cursor! + row[0].height > bottom + 0.01)) {
          paired = true; rowWidth = halfWidth; row = columns;
        }
      } catch (error) {
        if (!(error instanceof SlideLayoutError)) throw error;
        // A formula that cannot safely fit half width stays unchanged below.
      }
    }
    // Keep a short final formula/result with the preceding two points when
    // three readable columns use no more height than the existing pair. This
    // closes a run without creating a formula-only continuation page.
    const thirdUnit = units[index + 2], followingUnit = units[index + 3];
    if (paired && !authoredPair && thirdUnit && !thirdUnit.atomic && !isHeading(thirdUnit) &&
      ['text', 'latex'].includes(thirdUnit.elements[0].type) &&
      (!followingUnit || followingUnit.atomic || !['text', 'latex'].includes(followingUnit.elements[0].type))) {
      try {
        const thirdWidth = (usableWidth - gutter * 2) / 3;
        const three = [current, next!, thirdUnit.elements[0]].map(element => sized(element, thirdWidth, bodyHeight, options));
        if (Math.max(...three.map(element => element.height)) <= Math.max(...row.map(element => element.height))) {
          row = three; rowWidth = thirdWidth;
        }
      } catch (error) { if (!(error instanceof SlideLayoutError)) throw error; }
    }
    if (paired) index += row.length - 1;
    const rowHeight = Math.max(...row.map((element) => element.height));
    if (rowHeight > bodyHeight) {
      throw new SlideLayoutError('SLIDE_LAYOUT_OVERFLOW', `Element ${current.id} cannot fit without splitting its content.`);
    }
    if (cursor! + rowHeight > bottom + 0.01) startPage();
    for (const [column, element] of row.entries()) {
      page!.push({ ...element, left: paired ? margin + column * (rowWidth + gutter)
        : margin + (usableWidth - element.width) / 2, top: cursor! });
    }
    cursor! += rowHeight + gap;
  }
  return pages;
}

/** Consumers that opt in to pagination must expand before generating actions. */
export function expandGeneratedSlidePages(content: GeneratedSceneContent): GeneratedSceneContent[] {
  if (!('elements' in content)) return [content];
  const { continuationSlides, ...first } = content;
  return [first, ...(continuationSlides ?? [])];
}
