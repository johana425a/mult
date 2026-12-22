import { describe, expect, it } from 'vitest';
import { retainOriginalSourceImages } from '@/lib/server/classroom-source-references.cjs';

const image = (id: string, pageNumber?: number) => ({ id, src: `data:image/png;base64,${id}`, width: 600, height: 360, pageNumber });
const lesson = (title: string, speech: string) => [{
  id: 's1', stageId: 'stage', type: 'slide', title, order: 1,
  actions: [{ id: 'a1', type: 'speech', text: speech }], content: { type: 'slide', canvas: { id: 'c1', elements: [] } },
}];
const added = (title: string, speech: string, images: ReturnType<typeof image>[]) =>
  JSON.stringify(retainOriginalSourceImages(lesson(title, speech), images, 'stage').slice(1).map((scene: { title: string; actions: unknown; content: unknown }) =>
    [scene.title, scene.actions, scene.content]));

describe('pages that keep the original pictures', () => {
  it('speak Chinese in a Chinese lesson and never show an internal image ID', () => {
    const pages = added('有氧呼吸的三个阶段', '同学们好。', [image('img_1'), image('img_2', 7)]);
    expect(pages).toContain('原文对照：图 1');
    expect(pages).toContain('原文对照：PDF 第 7 页');
    expect(pages).toContain('资料原图，没有裁剪或修改。');
    expect(pages).not.toMatch(/Source reference|unaltered|Original source/);
    expect(pages.replace(/base64,img_\d/g, '')).not.toContain('img_');
  });

  it('stay English in an English lesson and in a language without its own words', () => {
    expect(added('Aerobic respiration', 'Hello.', [image('img_1')])).toContain('Source reference: figure 1');
    expect(added('好気呼吸の三段階', 'こんにちは。', [image('img_1')])).toContain('Source reference: figure 1');
  });

  it('are not added for a picture that the lesson already shows', () => {
    const scenes = lesson('有氧呼吸', '同学们好。') as Array<Record<string, unknown>>;
    (scenes[0].content as { canvas: { elements: unknown[] } }).canvas.elements.push({ type: 'image', src: 'img_1' });
    expect(retainOriginalSourceImages(scenes, [image('img_1')], 'stage')).toHaveLength(1);
  });
});
