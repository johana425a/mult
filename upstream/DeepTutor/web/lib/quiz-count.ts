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
/** The panel accepts the same range. Who asks for more gets this many, and is told so. */
export const MOST_QUIZ_QUESTIONS = 50;

// "两三道" is as many as its second word says.
const NUMBER =
  "\\d{1,3}|[二两三四五六七八九]?十[一二三四五六七八九]?|[一二两三四五六七八][二三四五六七八九]|[一二两三四五六七八九]";
// "第三题", "这三道题" and "前两道" speak about questions that already exist, "然后两道" does not.
const COUNTED = `(?<![第这那前上下每]\\s*|(?<![最然])后\\s*|[\\d.十一二两三四五六七八九])(${NUMBER})\\s*[来多几余]?\\s*`;
const COUNT = new RegExp(`${COUNTED}([道个条题]?)`, "gu");
/** Kinds of question that a paper names without the word "题". */
const NAMED =
  "名词解释|名解|单项选择|多项选择|不定项(?:选择)?|单选|多选|选择|判断|填空|简答|简述|问答|论述|计算|辨析|证明|翻译|改错|排序|匹配|连线|画图|作图|默写|完形填空|阅读理解|(?:实验|案例|材料)(?:设计|分析)";
const OTHER = "实验|案例|材料|综合|分析|应用|编程|作文|大|小";
const NAMED_FIRST = new RegExp(`^(?:${NAMED})`, "u");
// "简答题 3 道", "论述（2 道）" and "单选 10、多选 5": the kind stands in front.
const KIND_BEFORE = new RegExp(
  `(?:(?:${NAMED})[题类]?|(?:${OTHER})题)\\s*[：:（(×xX*]?\\s*(?:一?共|[出来要做考])?\\s*$`,
  "u",
);
const ENDS = new RegExp(`^\\s*(?:$|[，,、。；;！!？?）)\\]】\\n]|和|与|及|以及|加|再|${NAMED})`, "u");
// The words after "三道" go up to the next comma, bracket or number of questions.
const WORDS_END = new RegExp(`[\\s，,、。；;！!？?：:（()）]|各\\D?[\\d一二两三四五六七八九十]|${COUNTED}[道个条题]`, "u");
const JOINING = /(?:以及|还有|和|与|及|跟|加|再)$/;
/** "三道防线", "10 道一组" and "最后两道" count no new questions. */
const NO_QUESTIONS = /^\s*(?:防线|屏障|工序|程序|关卡|菜|光|门|墙|[为每]?一?[组页套轮])/;
/** "考我三个" asks for questions, "进去 100 个，出来 100 个" speaks about something else. */
const WANTED = /(?:(?<!出)来|出|考考?我|要|给我|做|练|再|题目?)\s*$/;
/** "关于两个光系统的题" says what they are about. */
const ABOUT = /(?:关于|有关|围绕|针对|根据|基于|按照?|讲|对|就|从)\s*$/;
const ENGLISH = new RegExp(
  `\\b(\\d{1,3}|${Object.keys(WORDS).join("|")})\\s+(?:more\\s+|new\\s+)?` +
    "(?:((?:[\\w/-]+\\s+){0,3}?)(?:questions?|exercises)" +
    "|((?:multiple|single)[- ]choice|true(?:/|[- ]or[- ])false|fill[- ]in(?:[- ]the)?[- ]blanks?|short[- ]answers?|definitions?|essays?|calculations?|MCQs?))\\b",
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
const KIND = new RegExp(
  `${NAMED}|^(?:${OTHER})$|(?:${OTHER})题|choice|true|blank|short|definition|essay|calculation|coding|written|MCQ`,
  "iu",
);
// "选择题和判断题各两道" asks for four, and so does "每种两道".
const EACH = /(?:各自?|(每[种类样个](?:题型?)?))(?:出|来|要|给我?|做)?\s*$/;
/** "一共 4 道" is the whole of its parts. */
const TOTAL = /(?:[一总]?共|[共总合]计|in total,?)\s*(?:出|来|要|是|有)?\s*$/i;
const LIST = /[、和与及跟]|以及/;

function valueOf(text: string): number {
  if (/^\d+$/.test(text)) return Number(text);
  const word = WORDS[text.toLowerCase()];
  if (word) return word;
  if (!text.includes("十")) return DIGITS[text.at(-1) ?? ""] ?? 0;
  const [tens, ones] = text.split("十");
  return (tens ? DIGITS[tens] : 1) * 10 + (ones ? DIGITS[ones] : 0);
}

/** To how many things "各" before a number applies; 1 when nothing says so. */
function shares(before: string, message: string): number {
  const each = EACH.exec(before);
  if (!each) return 1;
  // "每种两道：名词解释、简答、论述"
  const all = each[1] ? new Set(message.match(new RegExp(NAMED, "gu"))).size : 1;
  const text = before.replace(EACH, "");
  const clause = text.split(/[，,。；;：:！!？?（(\n]/).at(-1) ?? "";
  const listed = clause.split(LIST).filter((item) => item.trim()).length;
  const kinds = text.split(/[，,]|[、和与及跟]|以及/).reverse();
  const known = kinds.findIndex((item) => !KIND.test(item));
  const said = clause.match(new RegExp(`(${NUMBER})\\s*[个种类部章讲节册份]`, "u"));
  return Math.max(all, listed > 1 ? listed : said ? valueOf(said[1]) : 1, known < 0 ? kinds.length : known);
}

interface Count {
  start: number;
  end: number;
  count: number;
  kind: string;
  isTotal?: boolean;
}

/** The numbers of questions in a Chinese request, each with the kind it names. */
function chineseCounts(message: string): Count[] {
  const found: Count[] = [];
  for (const match of message.matchAll(COUNT)) {
    const [text, number, unit] = match;
    const end = match.index + text.length;
    const before = message.slice(0, match.index);
    const after = message.slice(end);
    const times = shares(before, message);
    const stop = after.search(WORDS_END);
    const words = (stop < 0 ? after : after.slice(0, stop)).replace(JOINING, "");
    const upToQuestion = unit === "题" ? null : /^(.*?)(?<![出命])题/u.exec(words);
    const named = NAMED_FIRST.exec(words)?.[0] ?? "";
    // "简答题 3 道", but not the "选择题" that "两道选择题" has counted already.
    const inFront = KIND_BEFORE.exec(before.slice(found.at(-1)?.end ?? 0));
    let kind = "";
    let read = 0;
    let isCount: boolean;
    if (inFront) {
      kind = inFront[0].match(KIND)?.[0] ?? "";
      isCount = "道题".includes(unit || "-") || Boolean(upToQuestion) || ENDS.test(after);
      if (!unit) isCount = /^\d+$/.test(number) && ENDS.test(after);
    } else {
      kind = upToQuestion?.[1] ?? (unit === "道" ? words : named);
      read = upToQuestion?.[0].length ?? kind.length;
      // "个" counts all kinds of things, "道" and "题" count questions only.
      isCount =
        unit === "道" ||
        unit === "题" ||
        (times > 1 && ENDS.test(after)) ||
        (Boolean(unit) &&
          !ABOUT.test(before) &&
          (Boolean(upToQuestion) ||
            (named
              ? ENDS.test(after.slice(named.length))
              : WANTED.test(before) && /^(?:$|[\s，,。；;！!吧呗])/.test(after))));
    }
    if (!isCount || NO_QUESTIONS.test(after) || (/最后\s*$/.test(before) && !KIND.test(kind))) continue;
    found.push({
      start: inFront ? match.index - inFront[0].length : match.index,
      end: end + read,
      count: valueOf(number) * times,
      kind: times > 1 ? "各" : kind.trim(),
      isTotal: !inFront && TOTAL.test(before),
    });
  }
  return found;
}

/**
 * Several parts add up: "两道选择题和一道填空题" asks for three. A number that
 * names no kind of question is the whole of the parts beside it: "4 道题：两道
 * 选择题、一道判断题、一道计算题" asks for four, not for eight. So is a number
 * whose parts follow it: "3 道关于酶的题：一道选择题、一道判断题、一道计算题".
 */
export function requestedQuestionCount(message: string): number | null {
  const found = [
    ...chineseCounts(message),
    ...[...message.matchAll(ENGLISH)].map(
      (match): Count => ({
        start: match.index,
        end: match.index + match[0].length,
        count: valueOf(match[1]),
        kind: (match[2] ?? match[3] ?? "").trim(),
      }),
    ),
  ].sort((left, right) => left.start - right.start);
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
  found.forEach(({ count, kind, isTotal }, at) => {
    const isPart = !isTotal && (kind || oneMore(at) || oneMore(at + 1));
    if (opened(at + 1) || (at === 0 && firstIsWhole) || !isPart) whole = Math.max(whole, count);
    else parts += count;
  });
  const total = Math.max(whole, parts);
  return total ? Math.min(total, MOST_QUIZ_QUESTIONS) : null;
}
