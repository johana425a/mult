/** DeepSteam (ADR 0059): recalculate what a lesson calculates. "20/(1+20/10) = 6.7" can be checked
 * without a model, and a learner copies such a line into the exam. Only plain numbers are judged;
 * a line with a variable, a unit or a power in the middle is left to the reader of the lesson. */

export interface WrongCalculation { line: string; stated: string; value: number }

function plainOperators(text: string): string {
  let line = text.replace(/\\(?:left|right|,|;|!|quad|displaystyle)\s*/g, '').replace(/\\d?t?frac/g, '\\frac');
  for (let previous = ''; previous !== line;) {
    previous = line;
    line = line.replace(/\\frac\s*\{([^{}]*)\}\s*\{([^{}]*)\}/g, '(($1)/($2))');
  }
  return line.replace(/\\times|\\cdot|[×·∙✕]/g, '*').replace(/\\div|÷/g, '/').replace(/[−–﹣－]/g, '-').replace(/＋/g, '+')
    .replace(/\\approx|≈|≒/g, '≈').replace(/＝/g, '=').replace(/（/g, '(').replace(/）/g, ')').replace(/[［]/g, '[')
    .replace(/(\d)[,，](?=\d{3}(?!\d))/g, '$1');
}

/** Value of numbers joined by + - * / and brackets; undefined when it is anything else. */
function evaluate(expression: string): number | undefined {
  const tokens: string[] = expression.match(/\d+(?:\.\d+)?|[-+*/()]/g) ?? [];
  if (!tokens.length || tokens.join('') !== expression.replace(/\s+/g, '')) return undefined;
  let at = 0;
  const factor = (): number => {
    const token = tokens[at++];
    if (token === '-') return -factor();
    if (token === '(') {
      const value = sum();
      return tokens[at++] === ')' ? value : NaN;
    }
    return token !== undefined && /^\d/.test(token) ? Number(token) : NaN;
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

export function wrongCalculations(text: string): WrongCalculation[] {
  const line = plainOperators(text);
  const wrong: WrongCalculation[] = [];
  const pattern = /([(\d][\d.()+\-*/ ]*[\d)])\s*([=≈])\s*(-?\d+(?:\.\d+)?)(\s*%)?/g;
  for (const match of line.matchAll(pattern)) {
    const [whole, expression, sign, stated, percent] = match;
    if (!/\d\)?\s*[-+*/]/.test(expression)) continue;
    // Part of a longer term on either side: "Km + 2*3 = 8", "= 3*2", "10^-3", "2.5 x 10^3".
    const before = line.slice(0, match.index).trimEnd().slice(-1);
    const after = line.slice(match.index! + whole.length);
    if (/[-+*/^(\[{\\\w%‰.)\]}]/.test(before) || /^\s*(?:[*/^(]|[-+]\s*\d|\.\d|x\s*10|\{)/.test(after)) continue;
    const value = evaluate(expression);
    if (value === undefined) continue;
    const given = Number(stated) * (percent ? 0.01 : 1);
    const decimals = (stated.split('.')[1] ?? '').length + (percent ? 2 : 0);
    // Less than one unit of the last printed digit: both 0.66 and 0.67 are fair for two thirds, 3 is not for 2.
    const allowed = Math.max(10 ** -decimals * 0.9999, sign === '≈' ? Math.abs(value) * 0.05 : 0);
    if (Math.abs(value - given) > allowed) wrong.push({ line: match[0].trim(), stated: stated + (percent ? '%' : ''), value: Number(value.toPrecision(4)) });
  }
  return wrong;
}
