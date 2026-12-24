import { describe, expect, it } from 'vitest';
import { generateSceneContent, type GeneratedSlideContent } from '@openmaic/generation';
import { bindSourceImages } from '@/lib/server/classroom-source-references.cjs';
import { compactAdjacentSlides, continuedTitle, numberContinuedPages } from '@/lib/server/classroom-compact-scenes.cjs';
import { buildClassroomSourceImages, picturesForPages, validClassroomImageSources } from '@/lib/server/classroom-image-sources';
import { createSourceContract, materialFirst, sourcePrompt, wrapGroundedAiCall } from '@/lib/server/source-grounding';
import type { ClassroomImageSource } from '@/lib/types/generation';

const png = (name: string) => `data:image/png;base64,${name}`;
const source = (index: number, asset: string, page: number, more: Partial<ClassroomImageSource> = {}): ClassroomImageSource => ({
  image_index: index, asset_id: asset, locator: { page, page_kind: 'pdf_physical' }, document_sha256: 'a'.repeat(64), source_document_name: '讲义.pdf', ...more });
const images = (sources: ClassroomImageSource[]) => buildClassroomSourceImages({ text: '讲义', images: sources.map(item => png(item.asset_id.replace(/\W/g, ''))), image_sources: sources });

describe('pictures of the material', () => {
  it('offers figures for a slide, and a whole page only where a figure may be left on it', () => {
    const all = images([
      source(1, 'pdf-page:1', 1, { role: 'page', has_figure: false }),
      source(2, 'pdf-page:2', 2, { role: 'page', has_figure: true }),
      source(3, 'pdf-page:2#1', 2, { role: 'figure' }),
      source(4, 'pdf-page:3', 3, { role: 'page', has_figure: true }),
      source(5, 'pdf-page:4', 4),
    ]);
    expect(all.map(image => image.role)).toEqual(['page', 'page', 'figure', 'page', 'page']);
    expect(picturesForPages(all).map(image => image.id)).toEqual(['img_3', 'img_4', 'img_5']);
  });

  it('refuses a picture description that nobody could have written', () => {
    expect(validClassroomImageSources([source(1, 'pdf-page:1', 1, { role: 'page', has_figure: true })], 1)).toBe(true);
    expect(validClassroomImageSources([{ ...source(1, 'pdf-page:1', 1), role: 'cover' }], 1)).toBe(false);
    expect(validClassroomImageSources([{ ...source(1, 'pdf-page:1', 1), has_figure: 'yes' }], 1)).toBe(false);
    expect(validClassroomImageSources([source(1, 'pdf-page:1#1', 1, { role: 'figure', shows: '第一行\n第二行' })], 1)).toBe(false);
    expect(validClassroomImageSources([source(1, 'pdf-page:1#1', 1, { role: 'figure', shows: '图'.repeat(201) })], 1)).toBe(false);
  });

  it('passes on what a figure shows, and a formula that was cut out to be compared', () => {
    const all = images([
      source(1, 'pdf-page:2#1', 2, { role: 'figure', shows: '两条直线在纵轴上相交' }),
      source(2, 'pdf-page:3#formula', 3, { role: 'original_formula_crop' }),
    ]);
    expect(all.map(image => [image.role, image.description])).toEqual([['figure', '两条直线在纵轴上相交'], ['formula', undefined]]);
    const prompt = sourcePrompt(createSourceContract('竞争性抑制', all, 100_000, '学会判断抑制类型')!);
    expect(prompt).toContain('img_1: figure from page 2');
    expect(prompt).toContain('两条直线在纵轴上相交');
    expect(prompt).toContain('img_2: a formula from page 3');
  });

  it('tells the model which pictures are pages and which are figures, without file names or hashes', () => {
    const all = images([source(1, 'pdf-page:2', 2, { role: 'page', has_figure: false }), source(2, 'pdf-page:2#1', 2, { role: 'figure' })]);
    const prompt = sourcePrompt(createSourceContract('竞争性抑制：表观 Km 增大。', all, 100_000, '学会判断抑制类型')!);
    expect(prompt).toContain('img_1: page 2 as it looks (text only)');
    expect(prompt).toContain('img_2: figure from page 2');
    expect(prompt).toContain('学会判断抑制类型');
    expect(prompt).not.toMatch(/讲义\.pdf|aaaaaaaa/);
  });

  it('puts the unchanged material and its pictures before the task of the page', async () => {
    const all = images([source(1, 'pdf-page:1', 1)]);
    const contract = createSourceContract('竞争性抑制：表观 Km 增大。', all, 100_000)!;
    let sent: ReturnType<typeof materialFirst> = [];
    await wrapGroundedAiCall(async (_system, user, pictures) => { sent = materialFirst(user, pictures!); return ''; }, contract)('SYSTEM', 'WRITE PAGE 3');
    const kinds = sent.map(part => part.type);
    expect(kinds.indexOf('image')).toBeGreaterThan(0);
    expect(kinds.at(-1)).toBe('text');
    expect((sent.at(-1) as { text: string }).text).toBe('WRITE PAGE 3');
    expect((sent[0] as { text: string }).text).toContain('表观 Km 增大');
  });
});

describe('pages with pictures and pages that continue', () => {
  it('puts the real picture into an interactive page that names it by its id', () => {
    const page = (html: string) => [{ id: 's1', type: 'interactive', content: { type: 'interactive', html } }];
    const bound = bindSourceImages(page('<img alt="图" src="img_1"><p>img_1</p>'), [{ id: 'img_1', src: png('AAAA') }]);
    expect(bound[0].content.html).toBe(`<img alt="图" src="${png('AAAA')}"><p>img_1</p>`);
    expect(() => bindSourceImages(page('<img src="img_9">'), [{ id: 'img_1', src: png('AAAA') }])).toThrow('SOURCE_REFERENCE_IMAGE');
  });

  it('says in the language of the title that a page continues', () => {
    expect([1, 2].map(number => continuedTitle('双倒数作图', number))).toEqual(['双倒数作图', '双倒数作图（续 2）']);
    expect(continuedTitle('Lineweaver-Burk plot', 3)).toBe('Lineweaver-Burk plot (continued 3)');
    expect(continuedTitle('酵素のはたらき', 2)).toBe('酵素のはたらき (continued 2)');
  });

  it('numbers continuing pages again after two of them were joined', () => {
    const slide = (id: string, outlineId: string, title: string) => ({ id, type: 'slide', outlineId, title, actions: [],
      content: { type: 'slide', canvas: { elements: [{ id: `${id}_t`, type: 'text', top: 50, content: '<p style="font-size:32px">题</p>' }, { id: `${id}_b`, type: 'text', top: 150, content: '正文' }] } } });
    const scenes = [slide('a', 'o', '作图'), slide('b', 'o_page_2', '作图（续 2）'), slide('c', 'o_page_3', '作图（续 3）')];
    const joined = compactAdjacentSlides(scenes, (content: { elements: unknown[] }) => content.elements.length > 3 ? [{}, {}] : [content]);
    expect(joined.map((scene: { title: string }) => scene.title)).toEqual(['作图', '作图（续 2）']);
    // A continued page that was made again and needed two pages carries two marks until it is numbered.
    const again = [slide('a', 'o', '作图'), slide('b', 'o_page_2', '作图（续 2）'), slide('c', 'o_page_2_page_2', '作图（续 2）（续 2）')];
    expect(numberContinuedPages(again).map((scene: { title: string }) => scene.title)).toEqual(['作图', '作图（续 2）', '作图（续 3）']);
  });
});

describe('a line drawn on a picture of the material', () => {
  /** The curve of the lecture, 545 x 392, with a vertical line through `at` of its width, as a model writes such a page. */
  const page = async (width: number, height: number, at = 0.5) => {
    const written = { background: { type: 'solid', color: '#ffffff' }, elements: [
      { id: 'title', type: 'text', left: 60, top: 50, width: 880, height: 66, content: '<p style="font-size:32px">氧合曲线</p>', defaultFontName: '', defaultColor: '#333333' },
      { id: 'curve', type: 'image', left: 60, top: 130, width, height, src: 'img_4', fixedRatio: true },
      { id: 'pressure', type: 'line', left: 60 + width * at, top: 140, width: 2, start: [0, 0], end: [0, height - 40], style: 'solid', color: '#b42318', points: ['', ''] },
      { id: 'text', type: 'text', left: 520, top: 130, width: 420, height: 102, content: '<p style="font-size:24px">沿这条竖线比较：同一氧分压下，pH 越低，饱和度越低。</p>', defaultFontName: '', defaultColor: '#333333' },
    ] };
    const picture = { id: 'img_4', src: png('AAAA'), pageNumber: 2, width: 545, height: 392 };
    const content = await generateSceneContent({ id: 's1', type: 'slide', title: '氧合曲线', description: '', keyPoints: ['同一氧分压'], order: 1 },
      async () => JSON.stringify(written), { assignedImages: [picture], imageMapping: { img_4: picture.src } }) as GeneratedSlideContent;
    const image = content.elements.find(element => element.type === 'image')!, line = content.elements.find(element => element.type === 'line')!;
    return { image: image as typeof image & { height: number }, line };
  };

  it('stays where it was drawn when the model rounded the size of the picture', async () => {
    // 288 for 287.7, and a height worked out with the proportions rounded to two digits.
    for (const [width, height] of [[400, 288], [300, 216], [283, 283 / 1.39]]) {
      const { image, line } = await page(width, height, 0.4);
      expect(image.width / image.height).toBeCloseTo(545 / 392, 9);
      expect(Math.abs(image.width - width)).toBeLessThan(2);
      expect((line.left - image.left) / image.width).toBeCloseTo(0.4, 2);
    }
  });

  it('is written again when the picture was given another shape, with the height that is right', async () => {
    // Neither a little too flat nor a square: in another box the line would meet another pressure.
    await expect(page(400, 270)).rejects.toThrow('with width 400 its height is 287.7');
    await expect(page(400, 400)).rejects.toThrow('with width 400 its height is 287.7');
  });
});
