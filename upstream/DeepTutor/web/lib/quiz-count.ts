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
  `(?<![第这那前后上下每\\d.十一二两三四五六七八九])(${NUMBER})\\s*` +
    "(?:[道个条]\\s*(?:[^\\s，,。；;！!？?、和与]{0,16}?题|(?=$|[\\s，,。；;！!吧呗]))" +
    "|(?:单选|多选|选择|判断|填空|简答|问答|论述|计算|应用|编程|小|大)?题)",
  "gu",
);
const ENGLISH = new RegExp(
  `\\b(\\d{1,3}|${Object.keys(WORDS).join("|")})\\s+(?:more\\s+)?(?:[\\w/-]+\\s+){0,3}?questions?\\b`,
  "gi",
);

function valueOf(text: string): number {
  if (/^\d+$/.test(text)) return Number(text);
  const word = WORDS[text.toLowerCase()];
  if (word) return word;
  if (!text.includes("十")) return DIGITS[text] ?? 0;
  const [tens, ones] = text.split("十");
  return (tens ? DIGITS[tens] : 1) * 10 + (ones ? DIGITS[ones] : 0);
}

/** Several parts add up: "两道选择题和一道填空题" asks for three. */
export function requestedQuestionCount(message: string): number | null {
  let total = 0;
  for (const pattern of [CHINESE, ENGLISH]) {
    for (const match of message.matchAll(pattern)) total += valueOf(match[1]);
  }
  return total >= 1 && total <= MOST_QUIZ_QUESTIONS ? total : null;
}
