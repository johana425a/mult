import { describe, expect, it } from 'vitest';
import { wrongCalculations } from '@/lib/server/lesson-arithmetic';

describe('calculations of a lesson (ADR 0059)', () => {
  it('finds a wrong result in text and in a formula', () => {
    expect(wrongCalculations('1/20 = 0.5')).toEqual([{ line: '1/20 = 0.5', stated: '0.5', value: 0.05 }]);
    expect(wrongCalculations(String.raw`v = \frac{100 \times 20}{15 + 20} = 75.1`)[0]).toMatchObject({ value: 57.14 });
    expect(wrongCalculations('先算分母：15 × (1 + 2/2) = 20。')[0]).toMatchObject({ value: 30 });
    expect(wrongCalculations('6/18 ＝ 25%')[0]).toMatchObject({ stated: '25%', value: 0.3333 });
    expect(wrongCalculations(String.raw`K_i = \frac{2}{30/15-1} = 3`)[0]).toMatchObject({ stated: '3', value: 2 });
  });

  it('accepts rounding, cut digits and an approximate sign', () => {
    for (const line of ['2/3 = 0.67', '2/3 = 0.66', '100 × 20 ÷ 35 ≈ 57', '1/3 ≈ 0.34', '6/18 = 33.3%', '1/25 = 0.04，1/40 = 0.025', '1,000 × 2 = 2000', '-1/30 = -0.033'])
      expect(wrongCalculations(line), line).toEqual([]);
  });

  it('leaves alone what it cannot read as plain numbers', () => {
    for (const line of ['Km + 2 × 3 = 8', '2 × 3 = 3 × 2', '1.0 × 10⁻³ = 0.001', '2.5 × 10^3 = 2500', '30 mmol/L ÷ 15 mmol/L = 2', 'α = 1 + [I]/Ki = 2', '第 3-5 页 = 重点', 'x2 + 1 = 4', 'Vmax/2 = 50', '3 + 4 = 7 × 1'])
      expect(wrongCalculations(line), line).toEqual([]);
  });
});
