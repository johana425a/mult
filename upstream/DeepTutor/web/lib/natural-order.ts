/**
 * The order in which people number their files.
 *
 * Chapter 2 comes before chapter 10. Chinese books also number their chapters
 * in words, and no collation puts 第二章 between 第一章 and 第三章. The service
 * sorts by the same rules in `deeptutor/utils/natural_order.py`.
 */
const WORDS = "零〇一二两三四五六七八九十百千";
// A number in words counts only where one is meant, as in 第三章, 三、绪论, （三）
// or 三年级. The 三 of 三羧酸循环 is a part of a word.
const NUMBER = new RegExp(
  `(?<=第)[${WORDS}]+` +
    `|(?<![^\\s/（(【\\[_-])[${WORDS}]+(?=[、.．,，:：)）】\\]\\s_-]|$)` +
    `|[${WORDS}]+(?=[章节讲课篇编卷册回题]|部分|单元|年级|学期)` +
    "|[上中下](?=[册卷编篇部)）】\\]])",
  "g",
);
const DIGITS = "零一二三四五六七八九";
const TENS: Record<string, number> = { 十: 10, 百: 100, 千: 1000 };
const PARTS: Record<string, number> = { 上: 1, 中: 2, 下: 3 };

function digitOf(word: string): number {
  if (word === "〇") return 0;
  return word === "两" ? 2 : DIGITS.indexOf(word);
}

function valueOf(number: string): number {
  if (number in PARTS) return PARTS[number];
  const words = [...number];
  // 二〇二六
  if (!words.some((word) => word in TENS)) return Number(words.map(digitOf).join(""));
  let total = 0;
  let digit = 0;
  for (const word of words) {
    if (word in TENS) {
      total += (digit || 1) * TENS[word];
      digit = 0;
    } else {
      digit = digitOf(word);
    }
  }
  return total + digit;
}

const collators = new Map<string | undefined, Intl.Collator>();

/** Compares two names for `sort`, in the reading order of `language`. */
export function byNumber(a: string, b: string, language?: string): number {
  let collator = collators.get(language);
  if (!collator) {
    collator = new Intl.Collator(language, { numeric: true, sensitivity: "base" });
    collators.set(language, collator);
  }
  const plain = (name: string) => name.replace(NUMBER, (number) => String(valueOf(number)));
  return collator.compare(plain(a), plain(b));
}
