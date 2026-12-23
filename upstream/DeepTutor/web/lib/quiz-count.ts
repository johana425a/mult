/**
 * The number of questions the learner wrote in the request itself.
 *
 * The settings panel always holds a number, because it starts at one. "出两道
 * 选择题" with an untouched panel used to give three questions. What is written
 * in the message is the newer and clearer wish, so it wins.
 */

const DIGITS: Record<string, number> = {
  一: 1, 二: 2, 两: 2, 三: 3, 四: 4, 五: 5, 六: 6, 七: 7, 八: 8, 九: 9,
};
const WORDS: Record<string, number> = {
  one: 1, two: 2, three: 3, four: 4, five: 5, six: 6, seven: 7, eight: 8, nine: 9, ten: 10,
};
/** The panel accepts the same range. */
export const MOST_QUIZ_QUESTIONS = 50;

const NUMBER = "\\d{1,3}|[二两三四五六七八九]?十[一二三四五六七八九]?|[一二两三四五六七八九]";
// "第三题", "这三道题" and "前两道" speak about questions that already exist.
const CHINESE = new RegExp(
  `(?<![第这那前后上下每]\\s*|[\\d.十一二两三四五六七八九])(${NUMBER})\\s*` +
    "(?:[道个条]\\s*(?:([^\\s，,。；;！!？?、和与]{0,16}?)题|(?=$|[\\s，,。；;！!吧呗]))" +
    "|(单选|多选|选择|判断|填空|简答|问答|论述|计算|应用|编程|小|大)?题)",
  "gu",
);
const ENGLISH = new RegExp(
  `\\b(\\d{1,3}|${Object.keys(WORDS).join("|")})\\s+(?:more\\s+)?((?:[\\w/-]+\\s+){0,3}?)questions?\\b`,
  "gi",
);
// "再出三道", "和一道选择题": one more part, not the whole of the others.
const ONE_MORE =
  /(?:再|另|另外|外加|加上?|还要|以及|和|与|及|\bplus|\band|\bthen)\s*(?:来|出|加|要|给我|make|give me|add)?\s*$/i;

function valueOf(text: string): number {
  if (/^\d+$/.test(text)) return Number(text);
  const word = WORDS[text.toLowerCase()];
  if (word) return word;
  if (!text.includes("十")) return DIGITS[text] ?? 0;
  const [tens, ones] = text.split("十");
  return (tens ? DIGITS[tens] : 1) * 10 + (ones ? DIGITS[ones] : 0);
}

/**
 * Several parts add up: "两道选择题和一道填空题" asks for three. A number that
 * names no kind of question is the whole of the parts beside it: "4 道题：两道
 * 选择题、一道判断题、一道计算题" asks for four, not for eight.
 */
export function requestedQuestionCount(message: string): number | null {
  const found = [CHINESE, ENGLISH]
    .flatMap((pattern) => [...message.matchAll(pattern)])
    .map((match) => ({
      start: match.index,
      end: match.index + match[0].length,
      count: valueOf(match[1]),
      kind: (match[2] ?? match[3] ?? "").trim(),
    }))
    .sort((left, right) => left.start - right.start);
  const oneMore = (at: number) =>
    at > 0 && at < found.length && ONE_MORE.test(message.slice(found[at - 1].end, found[at].start));
  let whole = 0;
  let parts = 0;
  found.forEach(({ count, kind }, at) => {
    if (kind || oneMore(at) || oneMore(at + 1)) parts += count;
    else whole = Math.max(whole, count);
  });
  const total = Math.max(whole, parts);
  return total >= 1 && total <= MOST_QUIZ_QUESTIONS ? total : null;
}
