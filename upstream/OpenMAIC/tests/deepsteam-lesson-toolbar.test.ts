import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it, vi } from 'vitest';

const state = {
  currentSceneId: 'two',
  stage: { sourceFidelity: { version: 2, status: 'open_points', openPoints: [{ sceneId: 'two', page: 2, note: 'A unit is missing.' }] } },
};
vi.mock('@/lib/store', () => ({ useStageStore: (select: (s: typeof state) => unknown) => select(state) }));
vi.mock('@/lib/hooks/use-i18n', () => ({ useI18n: () => ({ t: (key: string) => key }) }));
for (const [file, name] of [['@/components/stage/scene-renderer', 'SceneRenderer'], ['@/components/whiteboard', 'Whiteboard'],
  ['@/components/scene-renderers/classroom-complete', 'ClassroomCompletePageConnected'],
  ['@/components/canvas/slide-element-pick-overlay', 'SlideElementPickOverlay']]) vi.doMock(file, () => ({ [name]: () => null }));

const { CanvasArea } = await import('@/components/canvas/canvas-area');
const { CanvasToolbar } = await import('@/components/canvas/canvas-toolbar');
const page = { currentSceneIndex: 1, scenesCount: 4, engineState: 'idle', sidebarCollapsed: true, chatCollapsed: true,
  onToggleSidebar() {}, onToggleChat() {}, onPrevSlide() {}, onNextSlide() {}, onPlayPause() {}, onWhiteboardClose() {}, onTogglePresentation() {} };

/** The class names of the elements directly inside the outermost one. */
function children(markup: string): string[] {
  const found: string[] = [];
  let depth = 0;
  for (const [tag, close, name] of markup.matchAll(/<(\/?)(\w+)[^>]*>/g)) {
    if (close) { depth--; continue; }
    if (depth === 1) found.push(/class="([^"]*)"/.exec(tag)?.[1] ?? '');
    if (!tag.endsWith('/>') && name !== 'input') depth++;
  }
  return found;
}

describe('the bar below a lesson', () => {
  it('keeps the page buttons in one place when a page has a notice', () => {
    const markup = renderToStaticMarkup(createElement(CanvasToolbar, page as never));
    expect(markup).toContain('playerControls.openPoints');
    // Three groups. The outer two share the room that the middle one leaves.
    const groups = children(markup).map(name => name.split(' '));
    expect(groups).toHaveLength(3);
    for (const side of [groups[0], groups[2]]) expect(side).toEqual(expect.arrayContaining(['flex-1', 'basis-0']));
    expect(groups[1]).toContain('shrink-0');
    expect(groups[1]).not.toContain('flex-1');
  });

  it('prints the page number on a slide, and not over the button of a quiz report', () => {
    const show = (type: string) => renderToStaticMarkup(createElement(CanvasArea,
      { ...page, mode: 'playback', hideToolbar: true, currentScene: { id: 'two', type, title: 'Page', content: {} } } as never));
    expect(show('slide')).toContain('>02<');
    expect(show('quiz')).not.toContain('>02<');
  });
});
