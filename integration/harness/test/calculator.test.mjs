/** ADR-0088: arithmetic without a permission. Offline: no model, account or network. */
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { calculate, CALCULATE_TOOL } from '../calculator.mjs';

const value = step => calculate([step])[0].value;
const refused = step => { try { value(step); } catch (error) { return error.message; } return assert.fail(`${step} was not refused`); };

test('the usual order of operations', () => {
  for (const [step, expected] of Object.entries({
    '2 + 3 * 4': 14, '(2 + 3) * 4': 20, '10 - 4 - 3': 3, '24 / 4 / 2': 3, '-2^2': -4, '(-2)^2': 4, '2^3^2': 512,
    '2^-1': 0.5, '2**10': 1024, '2--2': 4, '2 * -3': -6, '3 × 4 ÷ 2 − 1': 5, '1e-3 * 5': 0.005, '1_000 + 1': 1001,
  })) assert.equal(value(step), expected, step);
});

test('a learner sees 0.3 for 0.1 + 0.2, and every digit of a whole number', () => {
  assert.equal(value('0.1 + 0.2'), 0.3);
  assert.equal(value('123456789012345'), 123456789012345);
  assert.ok(Object.is(value('0 * -1'), 0));
});

test('a double reciprocal plot from its table', () => {
  const found = Object.fromEntries(calculate(['S = [5, 10, 20, 40]', 'v = 100 * S / (10 + S)', 'm = slope(1/S, 1/v)',
    'b = intercept(1/S, 1/v)', 'Vmax = round(1/b, 6)', 'Km = round(m/b, 6)', 'r2(1/S, 1/v)']).map(step => [step.name, step.value]));
  assert.deepEqual([found.Vmax, found.Km, found['r2(1/S, 1/v)']], [100, 10, 1]);
});

test('functions agree with known values', () => {
  for (const [step, expected] of Object.entries({
    'sqrt(2)^2': 2, 'cbrt(-8)': -2, 'ln(e)': 1, 'log10(1000)': 3, 'log2(8)': 3, 'sin(pi/2)': 1, 'abs(-3)': 3,
    'mean([1, 2, 3])': 2, 'mean(1, 2, 3)': 2, 'median([3, 1, 2, 4])': 2.5, 'median(3, 1, 2)': 2, 'sum([1, 2], 3)': 6,
    'sd([2, 4, 4, 4, 5, 5, 7, 9])': 2.1380899353, 'min([3, 1]) + max([3, 1]) + count([3, 1])': 6,
    'factorial(5)': 120, 'factorial(0)': 1, 'comb(5, 2)': 10, 'comb(200, 2)': 19900, 'comb(5, 6)': 0, 'perm(5, 2)': 20, 'mod(-7, 3)': 2,
    'round(2.5)': 3, 'round(-2.5)': -3, 'round(1.005, 2)': 1.01, 'round(1234.5, -2)': 1200, 'round(1e-9, 3)': 0,
  })) assert.equal(value(step), expected, step);
});

test('lists are worked out value by value', () => {
  assert.deepEqual(value('[1, 2, 3]^2'), [1, 4, 9]);
  assert.deepEqual(value('1 / [5, 10]'), [0.2, 0.1]);
  assert.deepEqual(value('[1, 2] * [3, 4]'), [3, 8]);
  assert.deepEqual(value('round([1.234, 5.678], 1)'), [1.2, 5.7]);
});

test('steps may use the names before them, in any script', () => {
  assert.deepEqual(calculate(['倍数 = 30 / 10', 'I = 4', 'Ki = I / (倍数 - 1)']),
    [{ name: '倍数', value: 3 }, { name: 'I', value: 4 }, { name: 'Ki', value: 2 }]);
  assert.deepEqual(calculate(['a = 1', 'a = a + 1']).at(-1), { name: 'a', value: 2 });
  assert.deepEqual(calculate(['kcat(min⁻¹) = 120 / 2', 'kcat（s⁻¹） = kcat / 60']).at(-1), { name: 'kcat', value: 1 });
});

test('what cannot be worked out is refused with a way on', () => {
  assert.match(refused('log(10)'), /ln, log10 or log2/);
  assert.match(refused('5%'), /5\/100.*mod\(a, b\)/);
  assert.match(refused('2x'), /write \* for a multiplication/);
  assert.match(refused('10 mmol'), /leave units out/);
  assert.match(refused('1,000 + 1'), /write 1000/);
  assert.match(refused('Km + 1'), /Km has no value yet/);
  assert.match(refused('sum = 3'), /choose another name/);
  assert.match(refused('average([1, 2])'), /there is no function average\. The functions are sqrt, .*mean/);
  assert.match(refused('round(1, 2, 3)'), /round takes 1 to 2 values/);
  assert.match(refused('mean([])'), /mean takes 1 or more values/);
  assert.match(refused('[1, 2] + [1, 2, 3]'), /different lengths/);
  assert.match(refused('slope([1, 1], [1, 2])'), /no line/);
  assert.match(refused('1/0'), /division by zero/);
  for (const step of ['sqrt(-1)', 'ln(0)', '10^400', '1/10^400', 'factorial(171)', 'sum([1e308, 1e308])', '9'.repeat(400)]) assert.match(refused(step), /no such number/, step);
  for (const step of ['', '()', '(1', '1)', '[1', '3 *', 'x == 1', '1; 2', '"a"', 'a.b']) refused(step);
});

test('it is no way to run code or to keep the computer busy', () => {
  for (const step of ['constructor(1)', 'toString', '__proto__', 'hasOwnProperty(1)', 'process.exit()', 'import("fs")', 'require(1)', '`x`', 'x => 1']) refused(step);
  const started = Date.now();
  for (const step of ['('.repeat(1500) + '1' + ')'.repeat(1500), '1' + '^1'.repeat(1500), `[${'1,'.repeat(1500)}1]`, '1+'.repeat(3000) + '1']) refused(step);
  assert.equal(value('-'.repeat(3000) + '1'), 1);
  assert.throws(() => calculate(Array(61).fill('1')), /At most 60 steps/);
  assert.ok(Date.now() - started < 2000);
  const source = readFileSync(new URL('../calculator.mjs', import.meta.url), 'utf8');
  assert.doesNotMatch(source, /\bimport\b|\beval\b|new Function|\bprocess\b|\bfetch\b/);
});

test('the tool answers in lines, one for each step, and asks for a look at the units', () => {
  const answer = steps => CALCULATE_TOOL.output.render({ steps }, CALCULATE_TOOL.execute({ steps }))[0].text.split('\n');
  const plain = answer(['S = [5, 10]', '1/S', 'Km = 3/0.7']);
  assert.deepEqual(plain.slice(0, -1), ['S = [5, 10]', '1/S = [0.2, 0.1]', 'Km = 4.28571428571']);
  assert.match(plain.at(-1), /µmol and mol.*calculate again/);
  assert.match(answer(['dG = -30.5 + 2.579 * ln(0.25 * 1.65 / 2.25)']).at(-1), /inside a logarithm are in mol\/L.*calculate again/);
  // The example in the description has to work.
  const example = JSON.parse(CALCULATE_TOOL.description.match(/\[".*"\]/)[0]);
  assert.equal(calculate(example).at(-1).name, 'Km');
});

test('a quotient in mmol/L is told when its units cancel', () => {
  const check = units => CALCULATE_TOOL.output.render({ units, steps: ['ln(2)'] }, { results: [] })[0].text;
  for (const [units, named] of [['ATP、ADP、Pi：mmol/L；T：K', 'mmol/L'], ['c in µmol·L⁻¹', 'µmol·L⁻¹'], ['K⁺ (mM), T (K)', 'mM']]) {
    assert.ok(check(units).startsWith(`Not ready to answer: your units say ${named}, but`), units);
  }
  for (const units of ['ATP：mol/L（由 mmol/L 换算）', 'T: K; R: kJ/(mol·K)', 'v: mmol/min', 'none', undefined]) {
    assert.ok(check(units).startsWith('Check before you answer: concentrations inside a logarithm are in mol/L'), units);
  }
});

test('the units come before the formulas, because a model fills in the fields in their order', () => {
  assert.deepEqual(Object.keys(CALCULATE_TOOL.parameters), ['units', 'steps']);
  assert.ok(Object.values(CALCULATE_TOOL.parameters).every(field => field.required));
});
