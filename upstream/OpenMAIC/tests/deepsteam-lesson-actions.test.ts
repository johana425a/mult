// DeepSteam: one odd action in a model's reply must not keep the whole lesson
// page from being stored.
import { describe, expect, it, vi } from 'vitest';
import type { Scene } from '@/lib/types/stage';
import { hydrateClassroomFallbackScenes } from '@/lib/classroom/pbl-fallback-hydration';
import { validateAppScene } from '@/lib/document-store/validators';
import { generateSceneActions } from '../packages/@openmaic/generation/src/scene-generator';

const canvas = {
  id: 'slide-1',
  viewportSize: 1000,
  viewportRatio: 0.5625,
  theme: {
    backgroundColor: '#fff',
    themeColors: ['#000'],
    fontColor: '#000',
    fontName: 'Arial',
  },
  elements: [
    {
      id: 'title-1',
      type: 'text',
      content: '<p>糖酵解</p>',
      left: 0,
      top: 0,
      width: 100,
      height: 40,
      rotate: 0,
      defaultFontName: 'Arial',
      defaultColor: '#000',
    },
  ],
};
const outline = {
  id: 'o1',
  type: 'slide' as const,
  title: '糖酵解',
  description: '',
  keyPoints: ['ATP'],
  order: 1,
};

const actionsFrom = (reply: unknown, warn = vi.fn()) =>
  generateSceneActions(
    outline,
    { elements: canvas.elements } as unknown as Parameters<typeof generateSceneActions>[1],
    async () => JSON.stringify(reply),
    { logger: { debug: vi.fn(), info: vi.fn(), warn, error: vi.fn() } },
  );

const page = (actions: unknown): Scene =>
  ({
    id: 'scene-1',
    stageId: 'stage-1',
    type: 'slide',
    title: '糖酵解',
    order: 1,
    content: { type: 'slide', canvas },
    actions,
  }) as unknown as Scene;

describe('the actions of a lesson page', () => {
  it('keeps the name of an action whose parameters hold a type and an id of their own', async () => {
    const actions = await actionsFrom([
      { type: 'action', name: 'wb_open', params: { type: 'action' } },
      {
        type: 'action',
        name: 'spotlight',
        params: { type: 'action', elementId: 'title-1', id: 7 },
      },
      { type: 'text', content: '葡萄糖先被磷酸化。' },
    ]);
    expect(actions.map((action) => action.type)).toEqual(['wb_open', 'spotlight', 'speech']);
    expect(actions.every((action) => typeof action.id === 'string' && action.id)).toBe(true);
    expect(validateAppScene(page(actions))).toEqual({ valid: true });
  });

  it('leaves out what cannot be stored and keeps the rest', async () => {
    const warn = vi.fn();
    const actions = await actionsFrom(
      [
        { type: 'text', content: '第一句。' },
        { type: 'action', name: 'action', params: {} },
        { type: 'action', name: 'wb_draw_latex', params: { latex: 'x^2', x: '10', y: 20 } },
        { type: 'action' },
        { type: 'text', content: '第二句。' },
      ],
      warn,
    );
    expect(actions.map((action) => 'text' in action && action.text)).toEqual([
      '第一句。',
      '第二句。',
    ]);
    expect(warn).toHaveBeenCalledTimes(3);
    expect(validateAppScene(page(actions))).toEqual({ valid: true });
  });

  it('falls back to the plain narration when nothing usable is left', async () => {
    const actions = await actionsFrom([{ type: 'action', name: 'dance', params: {} }]);
    expect(actions.map((action) => action.type)).toEqual(['spotlight', 'speech']);
  });

  it('opens a lesson of an earlier version so that it can be stored', async () => {
    const speech = { id: 'a1', type: 'speech', text: '第一句。' };
    const stored = page([speech, { id: 'a2', type: 'action', elementId: 'title-1' }]);
    expect(validateAppScene(stored).valid).toBe(false);
    const [opened] = await hydrateClassroomFallbackScenes('stage-1', [stored]);
    expect(opened.actions).toEqual([speech]);
    expect(validateAppScene(opened)).toEqual({ valid: true });
  });
});
