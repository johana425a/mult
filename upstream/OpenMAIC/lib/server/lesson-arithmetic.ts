/** DeepSteam (ADR 0059): recalculate what a lesson calculates. "20/(1+20/10) = 6.7" can be checked
 * without a model, and a learner copies such a line into the exam. Only plain numbers are judged,
 * powers of them included; a line with a variable or a unit in the middle is left to the reader of the lesson. */

export interface WrongCalculation { line: string; stated: string; value: number }

const RAISED = '⁰¹²³⁴⁵⁶⁷⁸⁹';
/** Marks the power of ten in one number, as in 2.5 × 10^-3. A letter could be part of a word. */
const TEN = '\u23e8';

/** Powers in every spelling as ^(…): 40^{2.8}, 40^2.8, 40²·⁸. */
function plainPowers(text: string): string {
  return text.replace(new RegExp(`(?<=[\\d)])([⁺⁻]?)([${RAISED}]+)(?:[·.˙⋅]([${RAISED}]+))?`, 'g'), (_, sign: string, whole: string, part?: string) => {
    const digits = (raised: string) => [...raised].map(digit => RAISED.indexOf(digit)).join('');
    return `^(${sign === '⁻' ? '-' : ''}${digits(whole)}${part ? `.${digits(part)}` : ''})`;
  }).replace(/(?<=[\d)}]\s*)\^\s*(?:\{\s*([-−–]?\s*\d+(?:\.\d+)?)\s*\}|([-−–]?\d+(?:\.\d+)?))/g,
    (_, inBraces?: string, bare?: string) => `^(${(inBraces ?? bare)!.replace(/[−–]/, '-').replace(/\s/g, '')})`);
}

function plainOperators(text: string): string {
  let line = plainPowers(text.replace(/\\(?:left|right|,|;|!|quad|displaystyle)\s*/g, '')).replace(/\\d?t?frac/g, '\\frac');
  for (let previous = ''; previous !== line;) {
    previous = line;
    line = line.replace(/\\frac\s*\{([^{}]*)\}\s*\{([^{}]*)\}/g, '(($1)/($2))');
  }
  return line.replace(/\\times|\\cdot|[×·∙✕]/g, '*').replace(/\\div|÷/g, '/').replace(/[−–﹣－]/g, '-').replace(/＋/g, '+')
    .replace(/\\approx|≈|≒/g, '≈').replace(/＝/g, '=').replace(/（/g, '(').replace(/）/g, ')').replace(/[［]/g, '[')
    .replace(/(\d)[,，](?=\d{3}(?!\d))/g, '$1').replace(/(\d)\s*\*\s*10\s*\^\((-?\d+)\)/g, `$1${TEN}$2`);
}
const NUMBER = `\\d+(?:\\.\\d+)?(?:${TEN}-?\\d+)?`;
const TOKEN = new RegExp(`${NUMBER}|[-+*/^()]`, 'g');

/** Value of numbers joined by + - * / ^ and brackets; undefined when it is anything else. */
function evaluate(expression: string): number | undefined {
  const tokens: string[] = expression.match(TOKEN) ?? [];
  if (!tokens.length || tokens.join('') !== expression.replace(/\s+/g, '')) return undefined;
  let at = 0;
  const base = (): number => {
    const token = tokens[at++];
    if (token === '(') {
      const value = sum();
      return tokens[at++] === ')' ? value : NaN;
    }
    return token !== undefined && /^\d/.test(token) ? Number(token.replace(TEN, 'e')) : NaN;
  };
  const factor = (): number => {
    if (tokens[at] === '-') { at++; return -factor(); }
    const value = base();
    if (tokens[at] !== '^') return value;
    at++;
    return value ** factor();
  };
  const product = (): number => {
    let value = factor();
    while (tokens[at] === '*' || tokens[at] === '/') value = tokens[at++] === '*' ? value * factor() : value / factor();
    return value;
  };
  function sum(): number {
    let value = product();
    while (tokens[at] === '+' || tokens[at] === '-') value = tokens[at++] === '+' ? value + product() : value - product();
    return value;
  }
  const value = sum();
  return at === tokens.length && Number.isFinite(value) ? value : undefined;
}

const readable = (line: string): string => line.trim().replace(new RegExp(`${TEN}(-?\\d+)`, 'g'), ' × 10^$1').replace(/\^\((-?[\d.]+)\)/g, '^$1');

export function wrongCalculations(text: string): WrongCalculation[] {
  const line = plainOperators(text);
  const wrong: WrongCalculation[] = [];
  const pattern = new RegExp(`([(\\d][\\d.()+\\-*/^${TEN} ]*[\\d)])\\s*([=≈])\\s*(-?${NUMBER})(\\s*%)?`, 'g');
  for (const match of line.matchAll(pattern)) {
    const [whole, expression, sign, stated, percent] = match;
    if (!/\d\)?\s*[-+*/^]/.test(expression)) continue;
    // Part of a longer term on either side: "Km + 2*3 = 8", "= 3*2", "10^-3", "2.5 x 10^3".
    const before = line.slice(0, match.index).trimEnd().slice(-1);
    const after = line.slice(match.index! + whole.length);
    if (/[-+*/^(\[{\\\w%‰.)\]}]/.test(before) || /^\s*(?:[*/^(]|[-+]\s*\d|\.\d|x\s*10|\{)/.test(after)) continue;
    const value = evaluate(expression);
    if (value === undefined) continue;
    const [digits, ten = '0'] = stated.split(TEN), power = expression.includes('^');
    const given = Number(digits) * 10 ** Number(ten) * (percent ? 0.01 : 1);
    const decimals = (digits.split('.')[1] ?? '').length - Number(ten) + (percent ? 2 : 0);
    // A power is seldom a round number: the zeros at the end of 30600 stand for digits that were left out.
    const rounded = power && !digits.includes('.') ? /0*$/.exec(digits)![0].length : 0;
    // Less than one unit of the last printed digit: both 0.66 and 0.67 are fair for two thirds, 3 is not for 2.
    // "≈" also covers a result of numbers that were rounded before they were printed. A power is not worked out
    // by hand, so a learner compares every digit of it with the calculator.
    const allowed = Math.max(10 ** (rounded - decimals) * 0.9999, sign === '≈' && !power ? Math.abs(value) * 0.05 : 0);
    if (Math.abs(value - given) > allowed) {
      wrong.push({ line: readable(match[0]), stated: readable(stated) + (percent ? '%' : ''), value: Number(value.toPrecision(4)) });
    }
  }
  return wrong;
}
