import { describe, expect, it } from 'vitest';
import { describePlot, drawPlot, drawPlots, imageDimensionsFromDataUrl, layoutGeneratedSlidePages, plotElement, plotOf, readPlot,
  type GeneratedSlideContent, type PlotSpec, type PlottedImage } from '@openmaic/generation';
import { readLesson } from '@/lib/server/lesson-review';
import type { Scene } from '@/lib/types/stage';

const concentrations = [5, 10, 20, 40, 80];
const rate = (most: number, half: number) => concentrations.map((s): [number, number] => [s, most * s / (half + s)]);
const kinetics: PlotSpec = {
  xTitle: '1/[S] (L/mmol)', yTitle: '1/v (min/μmol)', xReciprocal: true, yReciprocal: true,
  series: [{ name: '无抑制剂', points: rate(100, 15), fit: 'line' }, { name: '加入抑制剂', points: rate(100, 30), fit: 'line' }],
};
const plotted = (spec: object) => drawPlots([{ id: 'plot_001', type: 'plot', left: 60, top: 130, width: 520, height: 360, ...spec }])[0] as unknown as PlottedImage;

describe('a plot drawn from the data of the material', () => {
  it('calculates the lines and where they cross the axes', () => {
    const [free, inhibited] = readPlot(kinetics).series;
    expect(free.line!.intercept).toBeCloseTo(1 / 100, 10);
    expect(free.line!.zero).toBeCloseTo(-1 / 15, 10);
    expect(inhibited.line!.intercept).toBeCloseTo(1 / 100, 10);
    expect(inhibited.line!.zero).toBeCloseTo(-1 / 30, 10);
    expect(describePlot(kinetics)).toMatch(/加入抑制剂: points \(0\.0125, 0\.01\d+\)/);
    expect(describePlot(kinetics)).toContain('crossing the vertical axis at 0.01 and the horizontal axis at -0.0333');
  });

  it('places every point to scale and writes the crossings', () => {
    const svg = drawPlot({ xTitle: 'x', yTitle: 'y', series: [{ points: [[0, 0], [1, 10], [4, 40]], fit: 'none' }] }, 520, 360);
    const at = [...svg.matchAll(/<circle cx="([\d.]+)" cy="([\d.]+)"/g)].map(match => [+match[1], +match[2]]);
    expect(at).toHaveLength(3);
    // A chart with named labels would put them at even distances.
    expect((at[2][0] - at[0][0]) / (at[1][0] - at[0][0])).toBeCloseTo(4, 1);
    expect((at[0][1] - at[2][1]) / (at[0][1] - at[1][1])).toBeCloseTo(4, 1);
    const crossed = drawPlot(kinetics, 520, 360);
    for (const value of ['0.01', '−0.0667', '−0.0333']) expect(crossed).toContain(`>${value}</text>`);
  });

  it('shows a shape without inventing numbers', () => {
    const svg = drawPlot({ xTitle: '[S]', yTitle: 'v', sketch: true, series: [{ name: '饱和曲线', points: [[0, 0], [1, 5], [4, 8], [10, 9]] }], notes: [{ x: 0, y: 9, text: 'Vmax' }] }, 520, 360);
    expect([...svg.matchAll(/<text[^>]*>([^<]*)</g)].map(match => match[1])).toEqual(['饱和曲线', 'v', '[S]', 'Vmax']);
    expect(describePlot({ sketch: true, series: [{ name: '饱和曲线', points: [[0, 0], [1, 5]] }] })).toContain('a sketch without numbers');
  });

  it('keeps names as text', () => {
    const svg = drawPlot({ xTitle: 'a < b & c', yTitle: '<b>v</b>', series: [{ name: '"x"', points: [[1, 1], [2, 2]] }] }, 520, 360);
    expect(svg).toContain('a &lt; b &amp; c');
    expect(svg).toContain('>v</text>');
    expect(svg).toContain('>&quot;x&quot;</text>');
  });

  it('tells the author of the page what is wrong with the data', () => {
    const broken: Array<[object, RegExp]> = [
      [{ series: [] }, /no series/], [{ series: [{ name: 'A', points: [[1, 2]] }] }, /A needs at least two points/],
      [{ series: [{ points: [[0, 1], [1, 2]] }], xReciprocal: true }, /0 has no reciprocal on the horizontal axis/],
      [{ series: [{ points: [['5', 1], [1, 2]] }] }, /pair of numbers/], [{ series: [{ points: [[1, 1], [1, 2]], fit: 'line' }] }, /only one position/],
    ];
    for (const [spec, reason] of broken) expect(() => plotted(spec)).toThrow(reason);
  });

  it('becomes a picture that keeps its data for the review, the narration and a second writing', () => {
    const element = plotted(kinetics);
    expect(element.type).toBe('image');
    expect(imageDimensionsFromDataUrl(element.src)).toEqual({ width: 520, height: 360 });
    expect(plotOf(element)).toEqual(kinetics);
    expect(plotOf({ ...element, plot: undefined })).toBeUndefined();
    expect(plotElement(element)).toMatchObject({ type: 'plot', left: 60, width: 520, xReciprocal: true, series: kinetics.series });
    const scene = { id: 's1', type: 'slide', title: '双倒数图', order: 1, actions: [], content: { type: 'slide', canvas: { elements: [element] } } } as unknown as Scene;
    expect(readLesson([scene])[0].lines).toEqual([expect.objectContaining({ label: 'plot', text: describePlot(kinetics) })]);
  });

  it('stands beside its text on the page', () => {
    const text = (id: string, top: number, content: string) => ({ id, type: 'text', left: 620, top, width: 320, height: 60, rotate: 0,
      content: `<p style="font-size: 20px;">${content}</p>`, defaultFontName: '', defaultColor: '#333333' });
    const pages = layoutGeneratedSlidePages({ elements: [
      { ...text('title', 40, '双倒数图'), left: 60, width: 880, content: '<p style="font-size: 32px;"><strong>双倒数图</strong></p>' },
      plotted(kinetics), text('a', 140, '两条直线交于纵轴：1/Vmax 不变。'), text('b', 240, '横轴截距由 −1/15 变为 −1/30：表观 Km 变大。'),
    ] } as unknown as GeneratedSlideContent);
    expect(pages).toHaveLength(1);
    const picture = pages[0].elements.find(element => element.type === 'image')!;
    const beside = pages[0].elements.filter(element => element.type === 'text').slice(1);
    expect((picture as PlottedImage).width).toBeGreaterThanOrEqual(420);
    for (const line of beside) expect(line.left).toBeGreaterThanOrEqual(picture.left + (picture as PlottedImage).width);
  });
});
