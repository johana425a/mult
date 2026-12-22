/**
 * The scheduler's reason for a review, in the reader's words.
 *
 * `SpacedRepetitionScheduler.review_reason` writes one English line, for example
 * `due in 3 hours; retrievability 93%; 1 lapse.`. Its parts are fixed forms, so
 * each one is matched here. `tests/r11/test_review_reason_wording.py` checks the
 * forms against the scheduler itself. A part that is not known is shown as it is.
 */
type Translate = (key: string, opts?: Record<string, unknown>) => string;

function span(text: string, t: Translate): string {
  const match = /^(\d+) (hour|day)s?$/.exec(text);
  if (!match) return t("a moment");
  return match[2] === "hour"
    ? t("{{n}} h", { n: match[1] })
    : t("{{n}} d", { n: match[1] });
}

const PARTS: Array<[RegExp, (match: RegExpExecArray, t: Translate) => string]> = [
  [/^due now$/, (_match, t) => t("Due now")],
  [/^due (.+) ago$/, (match, t) => t("Due {{span}} ago", { span: span(match[1], t) })],
  [/^due in (.+)$/, (match, t) => t("Due in {{span}}", { span: span(match[1], t) })],
  [
    /^retrievability (\d+)% below (\d+)% target$/,
    (match, t) =>
      t("Remembered about {{n}}%, below your {{target}}% goal", {
        n: match[1],
        target: match[2],
      }),
  ],
  [/^retrievability (\d+)%$/, (match, t) => t("Remembered about {{n}}%", { n: match[1] })],
  [/^(\d+) lapses?$/, (match, t) => t("Forgotten {{n}} times", { n: match[1] })],
  [/^recent failure$/, (_match, t) => t("recent failure")],
  [
    /^latest (.+) assessment: (\w+)$/,
    (match, t) =>
      t("Latest result from {{source}}: {{result}}", {
        source: t(match[1]),
        result: t(
          { correct: "Correct", incorrect: "Not quite", partial: "Partly right" }[match[2]] ??
            match[2],
        ),
      }),
  ],
];

export function reviewReason(reason: string, t: Translate): string {
  return reason
    .replace(/\.$/, "")
    .split("; ")
    .map((part) => {
      for (const [pattern, write] of PARTS) {
        const match = pattern.exec(part);
        if (match) return write(match, t);
      }
      return part;
    })
    .join(" · ");
}
