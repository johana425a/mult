/**
 * DeepSteam (ADR 0059): a plot with two numeric axes, drawn by the program from its data.
 * A chart places its points on evenly spaced names, so a straight line looks bent and an
 * intercept cannot be read. Here every point, line and crossing is calculated.
 */
import type { PPTImageElement } from '@openmaic/dsl';

type Point = [number, number];

export interface PlotSeries {
  name?: string;
  /** The data as given; reciprocals are taken by the program. */
  points: Point[];
  fit?: 'line' | 'smooth' | 'none';
}

export interface PlotSpec {
  xTitle?: string;
  yTitle?: string;
  xReciprocal?: boolean;
  yReciprocal?: boolean;
  /** Straight lines run on to both axes, and the crossings carry their values. */
  extend?: boolean;
  /** Only the shape of a relation: no numbers, no points. */
  sketch?: boolean;
  notes?: Array<{ x: number; y: number; text: string }>;
  series: PlotSeries[];
}

interface ReadSeries {
  name: string;
  points: Point[];
  fit: 'line' | 'smooth' | 'none';
  line?: { slope: number; intercept: number; zero?: number };
}

interface ReadPlot {
  xTitle: string;
  yTitle: string;
  extend: boolean;
  sketch: boolean;
  notes: Array<{ x: number; y: number; text: string }>;
  series: ReadSeries[];
}

export type PlottedImage = PPTImageElement & { plot: PlotSpec };

/** The first three slots hold for every pair of points; the shapes tell all of them apart without color. */
const COLORS = ['#257de0', '#f47230', '#00b894', '#6a4ce2', '#ec4647', '#191919'];
const INK = '#191919', QUIET = '#666666', GRID = '#e7e7e7', AXIS = '#8a8a8a';
const FONT = `'Microsoft YaHei','PingFang SC','Noto Sans CJK SC','Noto Sans SC',sans-serif`;

const words = (value: unknown, most: number): string =>
  (typeof value === 'string' ? value : '').replace(/<[^>]*>/g, '').replace(/\s+/g, ' ').trim().slice(0, most);
const finite = (value: unknown): value is number => typeof value === 'number' && Number.isFinite(value);
const short = (value: number): string => {
  if (!value) return '0';
  const size = Math.abs(value);
  return size >= 1e5 || size < 1e-4 ? value.toExponential(2).replace(/\.?0+e/, 'e').replace('e+', 'e') : String(Number(value.toPrecision(3)));
};

function leastSquares(points: Point[]): ReadSeries['line'] {
  const n = points.length;
  const meanX = points.reduce((sum, [x]) => sum + x, 0) / n, meanY = points.reduce((sum, [, y]) => sum + y, 0) / n;
  const spread = points.reduce((sum, [x]) => sum + (x - meanX) ** 2, 0);
  if (n < 2 || spread === 0) return undefined;
  const slope = points.reduce((sum, [x, y]) => sum + (x - meanX) * (y - meanY), 0) / spread;
  const intercept = meanY - slope * meanX;
  return { slope, intercept, ...(slope ? { zero: -intercept / slope } : {}) };
}

/** The data in the coordinates of the axes. Throws a sentence that tells the author of the page what is wrong. */
export function readPlot(spec: PlotSpec): ReadPlot {
  const fail = (reason: string): never => { throw new Error(`Plot not drawn: ${reason}`); };
  if (!Array.isArray(spec.series) || !spec.series.length) return fail('it has no series.');
  if (spec.series.length > COLORS.length) return fail(`at most ${COLORS.length} series fit one plot.`);
  const turned = (value: number, reciprocal: boolean | undefined, axis: string): number => {
    if (!reciprocal) return value;
    if (value === 0) return fail(`0 has no reciprocal on the ${axis} axis; leave that point out.`);
    return 1 / value;
  };
  const series = spec.series.map((item, index): ReadSeries => {
    const name = words(item?.name, 40);
    const label = name || `series ${index + 1}`;
    if (!Array.isArray(item?.points) || item.points.length < 2) return fail(`${label} needs at least two points.`);
    const points = item.points.map((point): Point => {
      if (!Array.isArray(point) || point.length !== 2 || !finite(point[0]) || !finite(point[1])) return fail(`every point of ${label} is a pair of numbers [x, y].`);
      return [turned(point[0], spec.xReciprocal, 'horizontal'), turned(point[1], spec.yReciprocal, 'vertical')];
    }).sort((a, b) => a[0] - b[0]);
    const fit = item.fit === 'line' || item.fit === 'smooth' ? item.fit : 'none';
    const line = fit === 'line' ? leastSquares(points) : undefined;
    if (fit === 'line' && !line) return fail(`${label} has only one position on the horizontal axis, so no line runs through it.`);
    return { name, points, fit, ...(line ? { line } : {}) };
  });
  return {
    xTitle: words(spec.xTitle, 60), yTitle: words(spec.yTitle, 60), series,
    extend: spec.extend ?? !!(spec.xReciprocal && spec.yReciprocal), sketch: spec.sketch === true,
    notes: (Array.isArray(spec.notes) ? spec.notes : []).filter(note => finite(note?.x) && finite(note?.y) && words(note?.text, 40))
      .slice(0, 6).map(note => ({ x: note.x, y: note.y, text: words(note.text, 40) })),
  };
}

/** What the plot shows, for whoever writes or checks the text beside it. */
export function describePlot(spec: PlotSpec): string {
  const plot = readPlot(spec);
  const axes = `horizontal axis ${plot.xTitle || 'x'}, vertical axis ${plot.yTitle || 'y'}`;
  if (plot.sketch) return `a sketch without numbers; ${axes}; ${plot.series.map((item, index) => item.name || `curve ${index + 1}`).join(', ')}`;
  return `${axes}; ${plot.series.map((item, index) => {
    const points = item.points.map(([x, y]) => `(${short(x)}, ${short(y)})`).join(' ');
    const line = item.line ? `; straight line with slope ${short(item.line.slope)}, crossing the vertical axis at ${short(item.line.intercept)}${
      item.line.zero === undefined ? '' : ` and the horizontal axis at ${short(item.line.zero)}`}` : item.fit === 'smooth' ? '; a smooth curve through the points' : '';
    return `${item.name || `series ${index + 1}`}: points ${points}${line}`;
  }).join('. ')}`;
}

function ticks(from: number, to: number, most: number): { values: number[]; label: (value: number) => string } {
  const rough = (to - from) / most, power = 10 ** Math.floor(Math.log10(rough));
  const step = [1, 2, 2.5, 5, 10].map(factor => factor * power).find(value => value >= rough * 0.999)!;
  const values: number[] = [];
  for (let index = Math.ceil(from / step - 1e-9); index * step <= to + step * 1e-9; index++) values.push(index * step);
  const decimals = Math.min(8, Math.max(0, -Math.floor(Math.log10(step) + 1e-9) + (Math.abs(step / power - 2.5) < 1e-9 ? 1 : 0)));
  const large = Math.max(Math.abs(from), Math.abs(to)) >= 1e5 || step < 1e-4;
  return { values, label: value => Math.abs(value) < step * 1e-6 ? '0' : large ? short(value) : value.toFixed(decimals) };
}

/** A curve through all points that never swings beyond them (Fritsch and Carlson). */
function smoothPath(points: Point[]): string {
  const slopes = points.slice(1).map(([x, y], index) => (y - points[index][1]) / ((x - points[index][0]) || 1e-12));
  const tangents = points.map((_, index) => {
    if (index === 0) return slopes[0];
    if (index === points.length - 1) return slopes[index - 1];
    return slopes[index - 1] * slopes[index] <= 0 ? 0 : 2 / (1 / slopes[index - 1] + 1 / slopes[index]);
  });
  return points.map(([x, y], index) => {
    if (!index) return `M${x.toFixed(1)} ${y.toFixed(1)}`;
    const [beforeX, beforeY] = points[index - 1], third = (x - beforeX) / 3;
    return `C${(beforeX + third).toFixed(1)} ${(beforeY + tangents[index - 1] * third).toFixed(1)} ${(x - third).toFixed(1)} ${(y - tangents[index] * third).toFixed(1)} ${x.toFixed(1)} ${y.toFixed(1)}`;
  }).join('');
}

function marker(kind: number, x: number, y: number, color: string): string {
  const style = `fill="${color}" stroke="#ffffff" stroke-width="2"`;
  if (kind === 1) return `<rect x="${(x - 6).toFixed(1)}" y="${(y - 6).toFixed(1)}" width="12" height="12" ${style}/>`;
  if (kind === 2) return `<path d="M${x.toFixed(1)} ${(y - 8).toFixed(1)}l8 14h-16z" ${style}/>`;
  if (kind === 3) return `<path d="M${x.toFixed(1)} ${(y - 8.5).toFixed(1)}l8.5 8.5l-8.5 8.5l-8.5 -8.5z" ${style}/>`;
  if (kind === 4) return `<path d="M${x.toFixed(1)} ${(y + 8).toFixed(1)}l8 -14h-16z" ${style}/>`;
  return `<circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="${kind === 5 ? 5 : 6.5}" ${style}/>`;
}

/** About how wide a text is drawn, in units of its font size. */
const wide = (value: string): number => [...value].reduce((sum, char) => sum + (/[\u2e80-\uffef]/.test(char) ? 1 : 0.56), 0);
const escape = (value: string): string => value.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');

export function drawPlot(spec: PlotSpec, width: number, height: number): string {
  const plot = readPlot(spec);
  const extended = plot.extend || plot.sketch;
  const xs = plot.series.flatMap(item => item.points.map(([x]) => x)).concat(plot.notes.map(note => note.x));
  const ys = plot.series.flatMap(item => item.points.map(([, y]) => y)).concat(plot.notes.map(note => note.y));
  if (plot.extend) for (const { line } of plot.series) {
    if (!line) continue;
    xs.push(0); ys.push(0, line.intercept);
    // A crossing far outside the data would squeeze the data into a corner.
    const reach = 1.5 * Math.max(...plot.series.flatMap(item => item.points.map(([x]) => Math.abs(x))));
    if (line.zero !== undefined && Math.abs(line.zero) <= reach) xs.push(line.zero);
  }
  const span = (values: number[], near: number): Point => {
    let low = Math.min(...values), high = Math.max(...values);
    // An axis that nearly reaches zero shows it.
    if (low > 0 && low < high * near) low = 0;
    if (high < 0 && high > low * near) high = 0;
    if (low === high) { low -= Math.abs(low) * 0.5 || 1; high += Math.abs(high) * 0.5 || 1; }
    const room = (high - low) * 0.06;
    return [low === 0 ? 0 : low - room, high === 0 ? 0 : high + room];
  };
  const [x0, x1] = span(xs, 0.25), [y0, y1] = span(ys, 0.5);

  const size = 15, named = plot.series.filter(item => item.name);
  const yTicks = ticks(y0, y1, Math.max(3, Math.min(6, Math.floor(height / 65))));
  const left = plot.sketch ? 30 : Math.max(36, Math.max(...yTicks.values.map(value => wide(yTicks.label(value)))) * size + 16);
  const right = 22, area = width - left - right;
  // The names stand in rows above the plot, each with its line and point.
  const rows: Array<Array<{ index: number; name: string; at: number }>> = [];
  if (named.length > 1 || (named.length === 1 && plot.series.length === 1)) {
    let at = 0;
    plot.series.forEach((item, index) => {
      const room = 40 + wide(item.name || `${index + 1}`) * size + 22;
      if (!rows.length || at + room > area) { rows.push([]); at = 0; }
      rows[rows.length - 1].push({ index, name: item.name || `${index + 1}`, at });
      at += room;
    });
  }
  const titleHeight = plot.yTitle ? 24 : 0;
  const onAxis = (value: number, low: number, high: number) => Math.abs(value) < (high - low) * 1e-3;
  const below = plot.sketch && plot.notes.some(note => onAxis(note.y, y0, y1)) ? 22 : 0;
  const top = 12 + rows.length * 25 + titleHeight, bottom = height - (plot.sketch ? 14 + below : 34) - (plot.xTitle ? 24 : 0);
  const xTicks = ticks(x0, x1, Math.max(3, Math.min(8, Math.floor(area / 75))));
  const px = (x: number) => left + (x - x0) / (x1 - x0) * area;
  const py = (y: number) => bottom - (y - y0) / (y1 - y0) * (bottom - top);
  const inside = (x: number, y: number) => x >= x0 - 1e-9 * (x1 - x0) && x <= x1 + 1e-9 * (x1 - x0) && y >= y0 - 1e-9 * (y1 - y0) && y <= y1 + 1e-9 * (y1 - y0);
  const label = (value: string, x: number, y: number, extra = '') =>
    `<text x="${x.toFixed(1)}" y="${y.toFixed(1)}" ${extra}>${escape(value)}</text>`;

  const out: string[] = [`<rect width="${width}" height="${height}" fill="#ffffff"/>`];
  rows.forEach((row, number) => row.forEach(({ index, name, at }) => {
    const y = 12 + number * 25 + 10, x = left + at;
    if (plot.series[index].fit !== 'none' || plot.sketch) out.push(`<line x1="${x.toFixed(1)}" y1="${y}" x2="${(x + 30).toFixed(1)}" y2="${y}" stroke="${COLORS[index]}" stroke-width="2.5"/>`);
    if (!plot.sketch) out.push(marker(index, x + 15, y, COLORS[index]));
    out.push(label(name, x + 38, y + 5, `fill="${INK}"`));
  }));
  if (plot.yTitle) out.push(label(plot.yTitle, 8, top - 11, `fill="${INK}"`));
  if (!plot.sketch) {
    for (const value of yTicks.values) out.push(`<line x1="${left.toFixed(1)}" y1="${py(value).toFixed(1)}" x2="${(left + area).toFixed(1)}" y2="${py(value).toFixed(1)}" stroke="${GRID}"/>`,
      label(yTicks.label(value).replace('-', '−'), left - 8, py(value) + 5, `text-anchor="end" fill="${QUIET}"`));
    for (const value of xTicks.values) out.push(`<line x1="${px(value).toFixed(1)}" y1="${top}" x2="${px(value).toFixed(1)}" y2="${bottom.toFixed(1)}" stroke="${GRID}"/>`,
      label(xTicks.label(value).replace('-', '−'), px(value), bottom + 21, `text-anchor="middle" fill="${QUIET}"`));
  }
  // The axes stand where they are zero, or at the edge when zero is not on the plot.
  const axisX = x0 <= 0 && x1 >= 0 ? px(0) : left, axisY = y0 <= 0 && y1 >= 0 ? py(0) : bottom;
  out.push(`<line x1="${axisX.toFixed(1)}" y1="${top}" x2="${axisX.toFixed(1)}" y2="${bottom.toFixed(1)}" stroke="${AXIS}" stroke-width="1.5"/>`,
    `<line x1="${left.toFixed(1)}" y1="${axisY.toFixed(1)}" x2="${(left + area).toFixed(1)}" y2="${axisY.toFixed(1)}" stroke="${AXIS}" stroke-width="1.5"/>`);
  if (plot.xTitle) out.push(label(plot.xTitle, left + area / 2, height - 10, `text-anchor="middle" fill="${INK}"`));

  // A value moves up until it covers no other text.
  const taken: Array<[number, number, number, number]> = [];
  const clear = (value: string, x: number, y: number, anchor: 'start' | 'middle' | 'end', step: number): string => {
    const long = wide(value) * size, from = anchor === 'end' ? x - long : anchor === 'middle' ? x - long / 2 : x;
    let at = y;
    for (let tries = 0; tries < 4 && taken.some(([l, t, r, b]) => from < r && from + long > l && at - size < b && at > t); tries++) at += step;
    taken.push([from - 3, at - size, from + long + 3, at + 3]);
    return label(value, x, at, `text-anchor="${anchor}" fill="${INK}" stroke="#ffffff" stroke-width="4" paint-order="stroke"`);
  };
  const crossings: string[] = [], seen: Point[] = [];
  const cross = (x: number, y: number, value: number, up: number) => {
    if (!inside(x, y) || plot.sketch) return;
    const at: Point = [px(x), py(y)];
    crossings.push(`<circle cx="${at[0].toFixed(1)}" cy="${at[1].toFixed(1)}" r="4" fill="#ffffff" stroke="${INK}" stroke-width="1.8"/>`);
    // Lines that meet on an axis share one value.
    if (seen.some(other => Math.hypot(other[0] - at[0], other[1] - at[1]) < 14)) return;
    seen.push(at);
    crossings.push(clear(short(value).replace('-', '−'), at[0] - 8, at[1] - up, 'end', -17));
  };
  plot.series.forEach((item, index) => {
    const stroke = `fill="none" stroke="${COLORS[index]}" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"`;
    if (item.line) {
      const { slope, intercept, zero } = item.line, at = (x: number) => intercept + slope * x;
      const first = item.points[0][0], last = item.points[item.points.length - 1][0];
      const from = extended && zero !== undefined && zero >= x0 ? Math.min(first, 0, zero) : extended && x0 <= 0 ? Math.min(first, 0) : first;
      const to = extended && zero !== undefined && zero <= x1 ? Math.max(last, 0, zero) : last;
      out.push(`<line x1="${px(from).toFixed(1)}" y1="${py(at(from)).toFixed(1)}" x2="${px(to).toFixed(1)}" y2="${py(at(to)).toFixed(1)}" ${stroke}/>`);
      if (plot.extend) {
        cross(0, intercept, intercept, 8);
        if (zero !== undefined) cross(zero, 0, zero, 10);
      }
    } else if (item.fit === 'smooth' || plot.sketch) out.push(`<path d="${smoothPath(item.points.map(([x, y]) => [px(x), py(y)]))}" ${stroke}/>`);
  });
  if (!plot.sketch) plot.series.forEach((item, index) => { for (const [x, y] of item.points) out.push(marker(index, px(x), py(y), COLORS[index])); });
  out.push(...crossings);
  for (const note of plot.notes) {
    const x = px(note.x), y = py(note.y);
    out.push(`<circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="3.5" fill="${INK}"/>`);
    // Lines usually rise to the right of an axis, so the free places are below it and to its left.
    if (plot.sketch && onAxis(note.y, y0, y1)) out.push(clear(note.text, x, y + 20, 'middle', 17));
    else if (onAxis(note.x, x0, x1)) out.push(plot.sketch ? clear(note.text, x - 9, y - 7, 'end', -17) : clear(note.text, x + 9, y + 19, 'start', 17));
    else if (x > left + area * 0.6) out.push(clear(note.text, x - 9, y - 9, 'end', -17));
    else out.push(clear(note.text, x + 9, y + 19, 'start', 17));
  }
  return `<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}" viewBox="0 0 ${width} ${height}" font-family="${FONT}" font-size="${size}">${out.join('')}</svg>`;
}

function dataUrl(svg: string): string {
  let bytes = '';
  for (const byte of new TextEncoder().encode(svg)) bytes += String.fromCharCode(byte);
  return `data:image/svg+xml;base64,${btoa(bytes)}`;
}

/** Turn every plot that a model described into a picture that keeps its data. */
export function drawPlots<T extends { type?: string }>(elements: T[]): T[] {
  return elements.map(element => {
    if (element?.type !== 'plot') return element;
    const { id, left, top, width, height, xTitle, yTitle, xReciprocal, yReciprocal, extend, sketch, notes, series } = element as unknown as PlotSpec & Record<string, unknown>;
    const spec: PlotSpec = JSON.parse(JSON.stringify({ xTitle, yTitle, xReciprocal, yReciprocal, extend, sketch, notes, series }, (_key, value) => value === null ? undefined : value));
    const between = (value: unknown, low: number, high: number, usual: number) => Math.round(Math.min(high, Math.max(low, finite(value) ? value : usual)));
    const size = { width: between(width, 420, 860, 520), height: between(height, 280, 440, 360) };
    return { id, type: 'image', left: finite(left) ? left : 60, top: finite(top) ? top : 130, ...size, rotate: 0, fixedRatio: true,
      src: dataUrl(drawPlot(spec, size.width, size.height)), plot: spec } as unknown as T;
  });
}

/** The plot of a picture element, or nothing for any other picture. */
export function plotOf(element: unknown): PlotSpec | undefined {
  const candidate = element as { type?: string; plot?: PlotSpec } | undefined;
  return candidate?.type === 'image' && candidate.plot && Array.isArray(candidate.plot.series) ? candidate.plot : undefined;
}

/** The same plot drawn for the place it got on the page: its letters keep their size. */
export function plotAt(element: PlottedImage): PlottedImage {
  const width = Math.round(element.width), height = Math.round(element.height);
  return { ...element, width, height, src: dataUrl(drawPlot(element.plot, width, height)) };
}

/** The element as its author wrote it, so that a page can be written again. */
export function plotElement(element: PlottedImage): Record<string, unknown> {
  const { id, left, top, width, height, plot } = element;
  return { id, type: 'plot', left, top, width, height, ...plot };
}
