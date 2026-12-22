import { describe, expect, it } from 'vitest';
import { createSourceContract, deliveredSourceEvidence, verifySourceAudit } from '@/lib/server/source-grounding';
import type { Scene } from '@/lib/types/stage';

/** One slide that shows the given lines, as the lesson generator stores them. */
const slide = (lines: string[]) => [{
  id: 'scene_1', stageId: 'stage_1', type: 'slide', title: lines[0], order: 0, actions: [],
  content: { type: 'slide', canvas: { id: 'slide_1', viewportSize: 1000, viewportRatio: 0.5625, theme: {},
    elements: lines.map((line, index) => ({ id: `el_${index}`, type: 'text', left: 0, top: index * 60, width: 900, height: 50, content: `<p>${line}</p>` })) } },
}] as unknown as Scene[];

function audit(source: string, lines: string[], choose: (unit: string, excerpts: Array<{ id: string; text: string }>) => string[]) {
  const contract = createSourceContract(source)!;
  const scenes = slide(lines);
  const { excerpts } = deliveredSourceEvidence(scenes, contract);
  return verifySourceAudit(contract, scenes, JSON.stringify({
    coverage: contract.units.map(unit => ({ sourceId: unit.id, channel: 'teaching', evidenceIds: choose(unit.text.trim(), excerpts),
      checkedSourceText: unit.text, why: `所选片段讲到了：${unit.text}` })),
    issues: [],
  }));
}

describe('source audit of short headings', () => {
  const source = '糖酵解\n\n糖酵解在细胞质基质中进行。\n\n无氧呼吸\n\n产物是乳酸，或者酒精和二氧化碳。';
  const lines = ['糖酵解', '糖酵解在细胞质基质中进行。', '无氧呼吸', '产物是乳酸，或者酒精和二氧化碳。'];
  const same = (unit: string, excerpts: Array<{ id: string; text: string }>) =>
    excerpts.filter(excerpt => excerpt.text.includes(unit) || unit.includes(excerpt.text)).map(excerpt => excerpt.id);

  it('accepts a heading of three or four characters that the lesson shows', () => {
    const result = audit(source, lines, same);
    expect(result.issues).toEqual([]);
    expect(result.passed).toBe(true);
  });

  it('lets a short excerpt stand beside a sufficient one', () => {
    const result = audit(source, lines, (unit, excerpts) => unit.startsWith('糖酵解在')
      ? excerpts.filter(excerpt => ['无氧呼吸', '糖酵解在细胞质基质中进行。'].includes(excerpt.text)).map(excerpt => excerpt.id) : same(unit, excerpts));
    expect(result.passed).toBe(true);
  });

  it('still refuses a short excerpt that the source unit does not contain', () => {
    const result = audit(source, [...lines, '同学们好'], (unit, excerpts) => unit === '无氧呼吸'
      ? excerpts.filter(excerpt => excerpt.text === '同学们好').map(excerpt => excerpt.id) : same(unit, excerpts));
    expect(result.passed).toBe(false);
    expect(result.issues.map(issue => issue.kind)).toContain('invalid_audit');
  });

  it('still refuses a heading that the lesson never shows', () => {
    const result = audit(source, lines.filter(line => line !== '无氧呼吸'), same);
    expect(result.issues.map(issue => issue.kind)).toContain('missing_source_unit');
  });
});
