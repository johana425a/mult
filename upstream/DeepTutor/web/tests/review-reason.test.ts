import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import path from "node:path";
import test from "node:test";

import { reviewReason } from "../lib/review-reason";

const zh = JSON.parse(readFileSync(path.join(process.cwd(), "locales/zh/app.json"), "utf8"));
const t = (key: string, opts?: Record<string, unknown>) =>
  String(zh[key] ?? key).replace(/\{\{(\w+)\}\}/g, (_match, name) => String(opts?.[name] ?? ""));

test("a review reason reads in the page's language", () => {
  assert.equal(
    reviewReason("due in moments; retrievability 93%; 1 lapse.", t),
    "片刻后该复习 · 大约还记得 93% · 忘过 1 次",
  );
  assert.equal(
    reviewReason(
      "due 3 days ago; retrievability 61% below 90% target; recent failure; latest Question Bank assessment: partial.",
      t,
    ),
    "3 天前就该复习 · 大约还记得 61%，低于 90% 的目标 · 近期失败 · 最近一次题库结果：部分正确",
  );
});

test("an unknown part is kept as it is", () => {
  assert.equal(reviewReason("due now; something new.", t), "现在该复习 · something new");
  assert.equal(reviewReason("", t), "");
});
