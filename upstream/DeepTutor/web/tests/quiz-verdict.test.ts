import assert from "node:assert/strict";
import test from "node:test";

import type { QuizQuestion } from "../lib/quiz-types";
import { judgedVerdict, needsJudging, ownVerdict } from "../lib/quiz-verdict";

function question(type: string, correct: string, options?: Record<string, string>): QuizQuestion {
  return {
    question_id: "q_1",
    question: "?",
    question_type: type,
    correct_answer: correct,
    explanation: "",
    ...(options ? { options } : {}),
  } as unknown as QuizQuestion;
}

test("a written answer is never a mistake by itself", () => {
  for (const type of ["short_answer", "written", "coding"]) {
    const item = question(type, "缺氧时 NAD+ 不足。");
    assert.equal(ownVerdict(item, "没有氧气，NADH 就不能再变回 NAD+。"), "ungraded");
    assert.equal(needsJudging(item), true);
  }
});

test("a blank accepts the same answer in another spelling", () => {
  const cases: [string, string[]][] = [
    ["氧气", ["氧气", " 氧气。", "「氧气」"]],
    ["$O_2$", ["O2", "O₂", "o2", "Ｏ２"]],
    ["氧气 / O₂", ["氧气", "O2", "氧气/O₂"]],
    ["氧气（O₂）", ["氧气", "O₂", "氧气(O2)"]],
    ["ATP合酶（又称复合体V）", ["ATP 合酶", "复合体V"]],
    ["10^{2}", ["10²", "10^2"]],
    ["−5", ["-5", "－5"]],
  ];
  for (const [reference, answers] of cases) {
    for (const answer of answers) {
      assert.equal(ownVerdict(question("fill_in_blank", reference), answer), "correct", `${reference} | ${answer}`);
    }
  }
});

test("a different blank stays open instead of being called right or wrong", () => {
  const cases: [string, string[]][] = [
    ["氧气", ["O2", "二氧化碳", ""]],
    ["0.5", ["05", "5", ".50"]],
    ["10²", ["102"]],
    ["-5", ["5"]],
    ["1/2", ["1", "2"]],
    ["m/s", ["m"]],
    ["线粒体；叶绿体", ["线粒体"]],
    ["f(x)", ["f", "x"]],
    ["受体（膜蛋白）", ["膜蛋白"]],
  ];
  for (const [reference, answers] of cases) {
    for (const answer of answers) {
      assert.equal(ownVerdict(question("fill_in_blank", reference), answer), "ungraded", `${reference} | ${answer}`);
    }
  }
});

test("choices and true or false are decided by the key", () => {
  const choice = question("choice", "A", { A: "细胞质基质", B: "线粒体" });
  assert.equal(ownVerdict(choice, "A"), "correct");
  assert.equal(ownVerdict(choice, "B"), "incorrect");
  assert.equal(needsJudging(choice), false);
  assert.equal(ownVerdict(question("concept", "False"), "false"), "correct");
  assert.equal(ownVerdict(question("concept", "False"), "true"), "incorrect");
});

test("the first line of an AI judgment carries the verdict", () => {
  assert.equal(judgedVerdict("✅ 正确：抓住了要点。\n- ❌ 没有错误"), "correct");
  assert.equal(judgedVerdict("\n⚠️ 部分正确"), "partial");
  assert.equal(judgedVerdict("**❌ 不正确**，应为氧气"), "incorrect");
  assert.equal(judgedVerdict("这道题答得不错。\n✅ 正确"), null);
  assert.equal(judgedVerdict(""), null);
});
