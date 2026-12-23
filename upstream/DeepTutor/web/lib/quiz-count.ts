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
    "(?:[道个条]\\s*(?:((?:(?!各\\D?[\\d一二两三四五六七八九十])[^\\s，,。；;！!？?、和与]){0,16}?)题|(?=$|[\\s，,。；;！!吧呗]))" +
    "|道\\s*(单选|多选|选择|判断|填空|简答|问答|论述|计算)(?=$|[\\s，,。；;！!、和与及])" +
    "|(单选|多选|选择|判断|填空|简答|问答|论述|计算|应用|编程|小|大)?题)",
  "gu",
);
const ENGLISH = new RegExp(
  `\\b(\\d{1,3}|${Object.keys(WORDS).join("|")})\\s+(?:more\\s+)?((?:[\\w/-]+\\s+){0,3}?)questions?\\b`,
  "gi",
);
// "再出三道" is one more part, not the whole of the others. "和一道选择题" is one
// too, unless it stands in a list that a whole has opened.
const MORE =
  /(?:再|另|另外|外加|还要|\bplus|\bthen)\s*(?:来|出|加|要|给我|make|give me|add)?\s*$/i;
const AND = /(?:加上?|以及|和|与|及|\band)\s*(?:来|出|要|给我|make|give me|add)?\s*$/i;
// "3 道关于酶的题：一道…" and "5 道题，其中…": the parts of that number follow.
const OPENS = /^[^，,。.;；!！?？\n]*[:：（(]|^[\s，,]*(?:其中|包括|包含|分别|including\b|of which\b)/i;
const CLOSED_BRACKETS = /[（(][^（()）]*[）)]/g;
/** What a question can be. "关于酶的题" says what it is about, not what it is. */
const KIND =
  /单选|多选|选择|判断|填空|简答|问答|论述|计算|应用|编程|解释|choice|true|blank|short|essay|calculation|coding|written/i;
// "选择题和判断题各两道" asks for four.
const EACH = /各自?(?:出|来|要|给我?|做)?\s*$/;
const LIST = /[、和与及跟]|以及/;

function valueOf(text: string): number {
  if (/^\d+$/.test(text)) return Number(text);
  const word = WORDS[text.toLowerCase()];
  if (word) return word;
  if (!text.includes("十")) return DIGITS[text] ?? 0;
  const [tens, ones] = text.split("十");
  return (tens ? DIGITS[tens] : 1) * 10 + (ones ? DIGITS[ones] : 0);
}

/** To how many things "各" before a number applies; 1 when nothing says so. */
function shares(before: string): number {
  if (!EACH.test(before)) return 1;
  const text = before.replace(EACH, "");
  const clause = text.split(/[，,。；;：:！!？?（(\n]/).at(-1) ?? "";
  const listed = clause.split(LIST).filter((item) => item.trim()).length;
  const kinds = text.split(/[，,]|[、和与及跟]|以及/).reverse();
  const known = kinds.findIndex((item) => !KIND.test(item));
  const said = clause.match(new RegExp(`(${NUMBER})\\s*[个种类部章讲节册份]`, "u"));
  return Math.max(1, listed > 1 ? listed : said ? valueOf(said[1]) : 1, known < 0 ? kinds.length : known);
}

/**
 * Several parts add up: "两道选择题和一道填空题" asks for three. A number that
 * names no kind of question is the whole of the parts beside it: "4 道题：两道
 * 选择题、一道判断题、一道计算题" asks for four, not for eight. So is a number
 * whose parts follow it: "3 道关于酶的题：一道选择题、一道判断题、一道计算题".
 */
export function requestedQuestionCount(message: string): number | null {
  const found = [CHINESE, ENGLISH]
    .flatMap((pattern) => [...message.matchAll(pattern)])
    .map((match) => {
      const times = shares(message.slice(0, match.index));
      return {
        start: match.index,
        end: match.index + match[0].length,
        count: valueOf(match[1]) * times,
        kind: times > 1 ? "各" : (match[2] ?? match[3] ?? match[4] ?? "").trim(),
      };
    })
    .sort((left, right) => left.start - right.start);
  const between = (at: number) =>
    at > 0 && at < found.length
      ? message.slice(found[at - 1].end, found[at].start).replace(CLOSED_BRACKETS, "")
      : "";
  const opened = (at: number) => OPENS.test(between(at)) && !MORE.test(between(at));
  const oneMore = (at: number) => MORE.test(between(at)) || (AND.test(between(at)) && !opened(at));
  const rest = found.slice(1);
  // "3 道关于酶的题，一道选择题、一道判断题、一道计算题"
  const firstIsWhole =
    rest.length > 1 &&
    !KIND.test(found[0].kind) &&
    rest.every(({ kind }) => KIND.test(kind)) &&
    rest.reduce((sum, { count }) => sum + count, 0) === found[0].count;
  let whole = 0;
  let parts = 0;
  found.forEach(({ count, kind }, at) => {
    const isPart = kind || oneMore(at) || oneMore(at + 1);
    if (opened(at + 1) || (at === 0 && firstIsWhole) || !isPart) whole = Math.max(whole, count);
    else parts += count;
  });
  const total = Math.max(whole, parts);
  return total >= 1 && total <= MOST_QUIZ_QUESTIONS ? total : null;
}
