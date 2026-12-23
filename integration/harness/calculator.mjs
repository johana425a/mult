/**
 * Arithmetic for the tutor that needs no permission (ADR-0088).
 *
 * It reads no file, opens no connection and starts no program, and it knows no
 * loops, so every calculation ends. Commands keep their card (ADR-0017): this
 * module understands formulas only and never runs code.
 */
const LIMITS = { steps: 60, length: 4000, items: 1000, depth: 60, whole: 1000 };

const fail = message => { throw new Error(message); };
/** Applies the work to numbers and, value by value, to lists of one length. */
const each = work => (...args) => {
  const lists = args.filter(Array.isArray);
  if (!lists.length) return work(...args);
  if (lists.some(list => list.length !== lists[0].length)) fail('the lists have different lengths');
  return lists[0].map((_, i) => work(...args.map(arg => (Array.isArray(arg) ? arg[i] : arg))));
};
/** "mean([1, 2, 3])" and "mean(1, 2, 3)" are the same. */
const all = work => (...args) => work(args.flat());
const sum = list => list.reduce((total, value) => total + value, 0);
const mean = list => sum(list) / list.length;
const middle = list => {
  const sorted = [...list].sort((a, b) => a - b);
  return (sorted[(sorted.length - 1) >> 1] + sorted[sorted.length >> 1]) / 2;
};
/** The sample standard deviation. */
const deviation = list => {
  if (list.length < 2) fail('a standard deviation needs at least two values');
  const centre = mean(list);
  return Math.sqrt(sum(list.map(value => (value - centre) ** 2)) / (list.length - 1));
};
/** The straight line of least squares through the points. */
const line = pick => (x, y) => {
  if (!Array.isArray(x) || !Array.isArray(y) || x.length !== y.length || x.length < 2) {
    fail('a line needs two lists of the same length: x first, then y');
  }
  const [mx, my] = [mean(x), mean(y)];
  const sxx = sum(x.map(value => (value - mx) ** 2));
  const sxy = sum(x.map((value, i) => (value - mx) * (y[i] - my)));
  const syy = sum(y.map(value => (value - my) ** 2));
  if (!sxx) fail('all x values are equal, so there is no line');
  return pick({ slope: sxy / sxx, intercept: my - (sxy / sxx) * mx, r2: syy ? sxy ** 2 / (sxx * syy) : 1 });
};
/** As at school: halves go away from zero, and 1.005 with two digits is 1.01. */
const round = (value, digits = 0) => {
  if (!Number.isInteger(digits) || Math.abs(digits) > 15) fail('the number of digits is a whole number up to 15');
  const [number, power] = Math.abs(value).toExponential().split('e');
  const units = Math.round(Number(`${number}e${Number(power) + digits}`));
  return Math.sign(value) * (digits < 0 ? units * 10 ** -digits : units / 10 ** digits);
};
/** n * (n-1) * ... with k factors, each divided by what the caller asks for. */
const falling = (n, k, divisor) => {
  if (![n, k].every(value => Number.isInteger(value) && value >= 0 && value <= LIMITS.whole)) {
    fail(`this needs whole numbers from 0 to ${LIMITS.whole}`);
  }
  let value = 1;
  for (let i = 1; i <= k; i += 1) value = value * (n - k + i) / divisor(i);
  return Math.round(value);
};

const numbers = work => [1, 1, each(work)];
const list = work => [1, Infinity, all(work)];
const fit = pick => [2, 2, line(pick)];
const FUNCTIONS = {
  ...Object.fromEntries(['sqrt', 'cbrt', 'exp', 'log10', 'log2', 'abs', 'sin', 'cos', 'tan', 'asin', 'acos', 'atan',
    'sinh', 'cosh', 'tanh', 'floor', 'ceil'].map(name => [name, numbers(Math[name])])),
  ln: numbers(Math.log),
  round: [1, 2, each(round)],
  mod: [2, 2, each((a, b) => a - b * Math.floor(a / b))],
  factorial: numbers(n => falling(n, n, () => 1)),
  comb: [2, 2, each((n, k) => falling(n, k, i => i))],
  perm: [2, 2, each((n, k) => falling(n, k, () => 1))],
  sum: list(sum), mean: list(mean), median: list(middle), sd: list(deviation), count: list(values => values.length),
  min: list(values => Math.min(...values)), max: list(values => Math.max(...values)),
  slope: fit(found => found.slope), intercept: fit(found => found.intercept), r2: fit(found => found.r2),
};
const CONSTANTS = { pi: Math.PI, e: Math.E };
const OPERATORS = {
  '+': each((a, b) => a + b),
  '-': each((a, b) => a - b),
  '*': each((a, b) => a * b),
  '/': each((a, b) => (b === 0 ? fail('division by zero') : a / b)),
  '^': each((a, b) => a ** b),
};
// Models copy these signs from the text of a question.
const SIGNS = { '**': '^', '×': '*', '·': '*', '⋅': '*', '÷': '/', '−': '-', '–': '-', '（': '(', '）': ')', '，': ',', '【': '[', '】': ']' };
const TOKEN = /\s*(?:(\d[\d_]*(?:\.\d*)?(?:[eE][+-]?\d+)?|\.\d+(?:[eE][+-]?\d+)?)|([\p{L}_][\p{L}\p{N}_]*)|(\*\*|[-+*/^()[\],×·⋅÷−–（），【】]))/uy;

const finite = value => {
  if ([value].flat().every(Number.isFinite)) return value;
  return fail('there is no such number: it is too large, or a root or logarithm of a number below zero');
};

function tokens(text) {
  const found = [];
  const source = text.trimEnd();
  TOKEN.lastIndex = 0;
  while (TOKEN.lastIndex < source.length) {
    const start = TOKEN.lastIndex;
    const match = TOKEN.exec(source);
    if (!match) {
      const [next] = source.slice(start).trimStart();
      fail(next === '%' ? 'write 5/100 for a percentage and mod(a, b) for a remainder' : `"${next}" has no meaning here`);
    }
    const [, number, name, sign] = match;
    if (number !== undefined) found.push({ text: number, number: finite(Number(number.replaceAll('_', ''))) });
    else if (name !== undefined) found.push({ text: name, name });
    else found.push({ text: sign, sign: SIGNS[sign] ?? sign });
  }
  return found;
}

/** Works out one formula with the usual order of operations. */
function evaluate(text, names) {
  const found = tokens(text);
  let at = 0;
  let depth = 0;
  const sign = (...signs) => (signs.includes(found[at]?.sign) ? found[at++].sign : undefined);
  const expect = wanted => { if (!sign(wanted)) fail(found[at] ? misplaced(found[at]) : `"${wanted}" is missing`); };
  const misplaced = token => (token.sign === ','
    ? 'a comma belongs only between the values of [a list] or a function: write 1000, not 1,000'
    : `"${token.text}" does not fit here: write * for a multiplication, and leave units out`);
  const operate = (operator, a, b) => finite(OPERATORS[operator](a, b));
  const values = close => {
    const read = [];
    if (sign(close)) return read;
    do read.push(sums()); while (sign(','));
    expect(close);
    return read;
  };
  function sums() {
    if ((depth += 1) > LIMITS.depth) fail('there are too many brackets inside each other');
    let value = products();
    for (let next = sign('+', '-'); next; next = sign('+', '-')) value = operate(next, value, products());
    depth -= 1;
    return value;
  }
  function products() {
    let value = signed();
    for (let next = sign('*', '/'); next; next = sign('*', '/')) value = operate(next, value, signed());
    return value;
  }
  function signed() {
    let negative = false;
    for (let next = sign('-', '+'); next; next = sign('-', '+')) negative = negative !== (next === '-');
    const value = power();
    return negative ? operate('-', 0, value) : value;
  }
  function power() {
    const base = single();
    if (!sign('^')) return base;
    // 2^3^2 is 2^(3^2), and a long chain must not exhaust the stack.
    if ((depth += 1) > LIMITS.depth) fail('there are too many powers inside each other');
    const value = operate('^', base, signed());
    depth -= 1;
    return value;
  }
  function single() {
    if (sign('(')) {
      const value = sums();
      expect(')');
      return value;
    }
    if (sign('[')) {
      const read = values(']');
      if (read.some(Array.isArray)) fail('a list holds single numbers');
      if (read.length > LIMITS.items) fail(`a list holds at most ${LIMITS.items} numbers`);
      return read;
    }
    const token = found[at] ?? fail('something is missing at the end');
    at += 1;
    if (token.number !== undefined) return token.number;
    const { name } = token;
    if (name === undefined) fail(misplaced(token));
    if (sign('(')) {
      const args = values(')');
      if (name === 'log') fail('log can mean two things: write ln, log10 or log2');
      if (!Object.hasOwn(FUNCTIONS, name)) fail(`there is no function ${name}. The functions are ${Object.keys(FUNCTIONS).join(', ')}`);
      const [least, most, work] = FUNCTIONS[name];
      if (args.length < least || args.length > most || !args.flat().length) {
        const count = most === least ? least : most === Infinity ? `${least} or more` : `${least} to ${most}`;
        fail(`${name} takes ${count} value${count === 1 ? '' : 's'}`);
      }
      return finite(work(...args));
    }
    if (names.has(name)) return names.get(name);
    if (Object.hasOwn(CONSTANTS, name)) return CONSTANTS[name];
    return fail(Object.hasOwn(FUNCTIONS, name) ? `${name} is a function: write ${name}(...)` : `${name} has no value yet: give it one in an earlier step`);
  }
  const value = sums();
  if (at < found.length) fail(misplaced(found[at]));
  return value;
}

/** 0.1 + 0.2 is 0.3 for a learner, and a whole number keeps all its digits. */
const tidy = value => (Array.isArray(value) ? value.map(tidy)
  : Number.isSafeInteger(value) ? value + 0 : Number(value.toPrecision(12)));

/** Works out the steps in order. "Km = m / b" gives the result a name for the steps after it. */
export function calculate(steps) {
  if (steps.length > LIMITS.steps) fail(`At most ${LIMITS.steps} steps in one call.`);
  const names = new Map();
  return steps.map(step => {
    try {
      if (step.length > LIMITS.length) fail('it is too long');
      // "kcat(1/s) = 120 / 2": a unit behind the name is only for the reader.
      const [, name, formula] = /^\s*(?:([\p{L}_][\p{L}\p{N}_]*)\s*(?:[(（][^()（）=]*[)）]\s*)?=(?!=))?([\s\S]*)$/u.exec(step);
      if (Object.hasOwn(FUNCTIONS, name ?? '')) fail(`${name} is a function: choose another name`);
      const value = evaluate(formula, names);
      if (name) names.set(name, value);
      return { name: name ?? formula.trim(), value: tidy(value) };
    } catch (error) {
      throw Object.assign(new Error(`Step "${step.length > 120 ? `${step.slice(0, 120)}…` : step}": ${error.message}.`), { code: 'CALCULATION_NOT_POSSIBLE' });
    }
  });
}

const LOGARITHM = /\b(?:ln|log10|log2)\s*\(/;
/** A concentration such as mmol/L, µmol·L⁻¹ or mM, with "m" or "µ" as `size`; without `size` it is in mol/L. */
const CONCENTRATION = /(?<![A-Za-zµμ])(?<size>[mµμun]?)(?:mol\s*[/·⋅]?\s*L(?:⁻¹|\^?-1)?|M)(?![A-Za-z])/g;

// Small models put mmol/L into a reaction quotient, or divide µmol by mol. They
// notice it when they are asked next to the result, and hardly ever before. The
// answer "the units cancel" needs to hear when they do.
function unitCheck({ units, steps }) {
  if (!steps.some(step => LOGARITHM.test(step))) {
    return 'Check before you answer: µmol and mol, or minutes and seconds, must not be mixed. If a number was not converted, calculate again.';
  }
  const written = [...(units ?? '').matchAll(CONCENTRATION)];
  return written.length && written.every(({ groups }) => groups.size)
    ? `Not ready to answer: your units say ${written[0][0]}, but concentrations inside a logarithm are in mol/L. They cancel only if as many of them stand above the line as below it, and [ADP][Pi]/[ATP] has one more above. Unless they cancel, convert them (2.5 mmol/L is 2.5e-3) and calculate again.`
    : 'Check before you answer: concentrations inside a logarithm are in mol/L (2.5 mmol/L is 2.5e-3). If they were not converted, calculate again.';
}

export const CALCULATE_TOOL = {
  name: 'calculate',
  description: 'Work out numbers exactly without asking the learner for permission. Use it instead of exec for every plain calculation: '
    + 'arithmetic, powers, roots, logarithms, averages and straight-line fits. Steps run in order and may name their result: '
    + '["S = [5, 10, 20, 40]", "v = [14, 25, 40, 57]", "m = slope(1/S, 1/v)", "b = intercept(1/S, 1/v)", "Km = m / b"]. '
    + 'The operators + - * / ^ also work value by value on lists. '
    + 'Numbers carry no units here: convert them first to units that fit together. '
    + `Functions: ${Object.keys(FUNCTIONS).join(', ')}. Constants: pi, e. Angles are in radians; sd divides by n-1.`,
  parameters: { units: { type: 'string', required: true, description: 'Fill this in first: the unit of every number after conversion, for example "ATP, ADP, Pi: mol/L; R: kJ/(mol K); T: K". Inside a logarithm concentrations are in mol/L. Write "none" for bare numbers.' },
    steps: { type: 'array', items: { type: 'string' }, required: true, description: 'Formulas in the order in which they are worked out, without units.' } },
  output: { schema: { type: 'json' }, render: (asked, { results }) => [{ type: 'text', text: [
    ...results.map(({ name, value }) => `${name} = ${Array.isArray(value) ? `[${value.join(', ')}]` : value}`),
    unitCheck(asked),
  ].join('\n') }] },
  isConcurrencySafe: () => true,
  execute: ({ steps }) => ({ results: calculate(steps) }),
};
