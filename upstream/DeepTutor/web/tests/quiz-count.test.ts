import assert from "node:assert/strict";
import test from "node:test";

import { requestedQuestionCount } from "../lib/quiz-count";
import { buildQuizWSConfig, DEFAULT_QUIZ_CONFIG } from "../lib/quiz-types";

test("a number of questions in the request is understood", () => {
  for (const [message, count] of [
    ["出两道选择题，关于细胞呼吸", 2],
    ["给我来5道题", 5],
    ["根据讲义出十二道判断题", 12],
    ["生成 20 题", 20],
    ["出三道关于唐朝的题", 3],
    ["考我三道", 3],
    ["来五道吧", 5],
    ["两道选择题和一道填空题", 3],
    ["出一道计算题", 1],
    ["make 4 questions about limits", 4],
    ["Give me three multiple-choice questions on cells", 3],
    ["ten more hard questions please", 10],
  ] as const) {
    assert.equal(requestedQuestionCount(message), count, message);
  }
});

test("a whole and its parts are not added together", () => {
  for (const [message, count] of [
    // Seen with a real model: this one brought eight questions.
    ["根据第一讲讲义出 4 道题：两道选择题、一道判断题、一道计算题，难度中等。", 4],
    ["出五道题，其中两道选择题", 5],
    ["两道选择题、一道判断题、一道计算题，一共 4 道题", 4],
    ["出4道题，4道题都要中等难度", 4],
    ["出 4 道题，第 4 道题要难一点", 4],
    ["make 5 questions: three multiple-choice questions and two calculation questions", 5],
    ["Give me 4 questions, including one essay question", 4],
    // The parts are more exact than a whole that does not fit them.
    ["出 3 道题：两道选择题、两道计算题", 4],
    // One more part is not part of a whole.
    ["先来两道题热身，再出三道计算题", 5],
    ["出两道题和一道选择题", 3],
    ["两道选择题、两道关于抑制剂的题", 4],
  ] as const) {
    assert.equal(requestedQuestionCount(message), count, message);
  }
});

test("other numbers are left alone", () => {
  for (const message of [
    "关于光合作用出题",
    "第三题我不懂，围绕它出题",
    "把这三道题改成填空题",
    "前两道太简单了",
    "第 4 道题我不懂，围绕它出题",
    "关于第 2 章出题",
    "1789 年法国大革命",
    "三个阶段的产物有什么不同",
    "一个葡萄糖产生多少 ATP",
    "出几道题",
    "出 300 道题",
    "questions about World War 2",
    "quiz me on the three stages of respiration",
  ]) {
    assert.equal(requestedQuestionCount(message), null, message);
  }
});

test("the number in the message wins over the panel, a chosen mix of types does not change", () => {
  assert.equal(buildQuizWSConfig(DEFAULT_QUIZ_CONFIG, "出两道选择题").num_questions, 2);
  assert.equal(buildQuizWSConfig(DEFAULT_QUIZ_CONFIG, "关于极限出题").num_questions, 3);
  const mix = {
    ...DEFAULT_QUIZ_CONFIG,
    num_questions: 4,
    question_types: ["choice" as const, "written" as const],
    per_type_counts: { choice: 3, written: 1 },
  };
  const sent = buildQuizWSConfig(mix, "出两道题");
  assert.equal(sent.num_questions, 4);
  assert.deepEqual(sent.per_type_counts, { choice: 3, written: 1 });
});
