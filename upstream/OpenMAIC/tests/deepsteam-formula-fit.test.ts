import { describe, expect, it } from 'vitest';
import { fitFormula } from '@/components/slide-renderer/components/element/LatexElement/fit-formula';

/** The fonts of a page: nothing has arrived until `arrive` is called. */
function lateFonts() {
  const listeners = new Set<() => void>();
  let settle = () => {};
  const ready = new Promise<void>(resolve => { settle = resolve; });
  return {
    fonts: { ready, addEventListener: (_: 'loadingdone', f: () => void) => { listeners.add(f); },
      removeEventListener: (_: 'loadingdone', f: () => void) => { listeners.delete(f); } },
    listeners,
    async arrive() { settle(); await ready; listeners.forEach(f => f()); },
  };
}

describe('a formula in its box', () => {
  // Measured in the app: 1+1=2; 2+2=4; 4-2=2 ATP in a box of 481.8px.
  const box = { width: 481.8, height: 34 };

  it('is measured again when its letters have arrived', async () => {
    const formula = { scrollWidth: 320, scrollHeight: 23 }, late = lateFonts();
    let scale = 1;
    fitFormula(formula, box, value => { scale = value; }, late.fonts);
    expect(formula.scrollWidth * scale).toBeLessThanOrEqual(box.width);
    formula.scrollWidth = 338;
    expect(formula.scrollWidth * scale).toBeGreaterThan(box.width);
    await late.arrive();
    expect(formula.scrollWidth * scale).toBeLessThanOrEqual(box.width);
  });

  it('leaves a page that is no longer shown alone', async () => {
    const formula = { scrollWidth: 320, scrollHeight: 23 }, late = lateFonts();
    let shown = 0;
    const end = fitFormula(formula, box, () => { shown++; }, late.fonts);
    expect(shown).toBe(1);
    end();
    await late.arrive();
    expect(shown).toBe(1);
    expect(late.listeners.size).toBe(0);
  });

  it('works where the page has no list of fonts', () => {
    let scale = 0;
    fitFormula({ scrollWidth: 100, scrollHeight: 20 }, { width: 50, height: 20 }, value => { scale = value; }, undefined);
    expect(scale).toBe(0.5);
  });
});
