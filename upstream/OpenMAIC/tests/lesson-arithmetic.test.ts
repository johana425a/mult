import { describe, expect, it } from 'vitest';
import { wrongCalculations } from '@/lib/server/lesson-arithmetic';

describe('calculations of a lesson (ADR 0059)', () => {
  it('finds a wrong result in text and in a formula', () => {
    expect(wrongCalculations('1/20 = 0.5')).toEqual([{ line: '1/20 = 0.5', stated: '0.5', value: 0.05, right: '0.05' }]);
    expect(wrongCalculations(String.raw`v = \frac{100 \times 20}{15 + 20} = 75.1`)[0]).toMatchObject({ value: 57.14 });
    expect(wrongCalculations('先算分母：15 × (1 + 2/2) = 20。')[0]).toMatchObject({ value: 30 });
    expect(wrongCalculations('6/18 ＝ 25%')[0]).toMatchObject({ stated: '25%', value: 0.3333 });
    expect(wrongCalculations(String.raw`K_i = \frac{2}{30/15-1} = 3`)[0]).toMatchObject({ stated: '3', value: 2 });
  });

  it('accepts rounding, cut digits and an approximate sign', () => {
    for (const line of ['2/3 = 0.67', '2/3 = 0.66', '100 × 20 ÷ 35 ≈ 57', '1/3 ≈ 0.34', '6/18 = 33.3%', '1/25 = 0.04，1/40 = 0.025', '1,000 × 2 = 2000', '-1/30 = -0.033'])
      expect(wrongCalculations(line), line).toEqual([]);
  });

  it('works out powers in every spelling', () => {
    // Values a model guessed in a lesson about haemoglobin; a pocket calculator shows 30603 and 9161.
    expect(wrongCalculations('40²·⁸ ≈ 30,500；26²·⁸ ≈ 9,240')).toEqual([
      { line: '40^2.8 ≈ 30500', stated: '30500', value: 30600, right: '30600' }, { line: '26^2.8 ≈ 9240', stated: '9240', value: 9161, right: '9161' }]);
    expect(wrongCalculations(String.raw`Y=\frac{40^{2.8}}{26^{2.8}+40^{2.8}}\approx 0.67`)[0]).toMatchObject({ stated: '0.67', value: 0.7696 });
    expect(wrongCalculations('2.5 × 10⁻³ ÷ (5 × 10⁻⁴) = 0.5')[0]).toMatchObject({ value: 5 });
    expect(wrongCalculations('2³ × 3 = 18')[0]).toMatchObject({ line: '2^3 * 3 = 18', value: 24 });
    expect(wrongCalculations('10⁻⁴ × 10⁻⁴ = 10')[0]).toMatchObject({ right: '1 × 10^-8' });
    for (const line of ['40²·⁸ ≈ 30,600；26²·⁸ ≈ 9,160', '40^2.8 = 30603', '40²·⁸ ≈ 3.06 × 10⁴', String.raw`Y=\frac{40^{2.8}}{26^{2.8}+40^{2.8}}\approx 0.77`,
      '1.0 × 10⁻³ = 0.001', '2.5 × 10^3 = 2500', '2.5×10⁻³/5×10⁻⁴ = 5', '10⁻³ × 10³ = 1', '2 × 3 = 6¹', '4 × 10⁻⁵ + 1 × 10⁻⁵ = 5 × 10⁻⁵'])
      expect(wrongCalculations(line), line).toEqual([]);
  });

  it('reads a percentage in every spelling of a formula', () => {
    // Lessons of a real model: each of these was right, and the learner was told "算得不对，应为 0.4762".
    for (const line of [String.raw`(0.31-0.21)\div0.21\approx48\%`, String.raw`\frac{0.31-0.21}{0.21}\approx 47.6\,\%`, String.raw`12000/30000=40~\%`,
      String.raw`1-\frac{65}{102.5}\approx 36.6\ \%`, String.raw`\frac{1}{4}=25\text{%}`, String.raw`\frac{1}{4}=25\mathrm{\%}`, '1/4 = 25％',
      '0.1 / 0.4 × 100 = 25%', String.raw`\frac{0.1}{0.4}\times 100\% = 25\%`, '3/250 = 12‰', String.raw`\frac{3}{250}=12\permil`])
      expect(wrongCalculations(line), line).toEqual([]);
    expect(wrongCalculations(String.raw`\frac{0.31-0.21}{0.21}\approx 58\%`)).toEqual([
      { line: '(0.31-0.21)/0.21≈ 58%', stated: '58%', value: 0.4762, right: '47.62%' }]);
    expect(wrongCalculations(String.raw`\frac{4}{7}\approx 67.1\%`)[0]).toMatchObject({ line: '4/7≈ 67.1%', right: '57.14%' });
    expect(wrongCalculations('5/4 = 1.25%')[0]).toMatchObject({ right: '125%' });
  });

  it('does not judge a result in a larger or smaller unit', () => {
    for (const line of [String.raw`RT=8.314\times310.15=2.5786\ \mathrm{kJ/mol}`, String.raw`\frac{8.314\times310.15}{96485}=26.73\ \mathrm{mV}`, '0.02 × 50 = 1000 μmol', '5700 × 2 = 11.4 千焦', '√(9 + 16) = 5'])
      expect(wrongCalculations(line), line).toEqual([]);
    // Ten times too much is a slip and no other unit, and without a unit there is nothing to convert.
    expect(wrongCalculations('0.25 × 4 = 10 mmol')[0]).toMatchObject({ right: '1' });
    expect(wrongCalculations('8.314 × 310.15 = 2.5786')[0]).toMatchObject({ right: '2579' });
    expect(wrongCalculations('15 × 20 = 1 mol')[0]).toMatchObject({ right: '300' });
  });

  it('leaves alone what it cannot read as plain numbers', () => {
    for (const line of ['Km + 2 × 3 = 8', '2 × 3 = 3 × 2', '10⁻³ mol/L = 1 mmol/L', 'e^{-0.5} = 0.5', 'x² + 2² = 5', '30 mmol/L ÷ 15 mmol/L = 2', 'α = 1 + [I]/Ki = 2', '第 3-5 页 = 重点', 'x2 + 1 = 4', 'Vmax/2 = 50', '3 + 4 = 7 × 1'])
      expect(wrongCalculations(line), line).toEqual([]);
  });
});
