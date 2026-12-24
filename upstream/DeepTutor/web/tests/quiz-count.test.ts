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
    ["出三道关于各种酶的题", 3],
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
    ["出两道关于糖酵解的题和三道关于三羧酸循环的题", 5],
    ["出一道选择题：四个选项，再出两道计算题", 3],
    ["出两道选择题（带解析）和一道判断题", 3],
  ] as const) {
    assert.equal(requestedQuestionCount(message), count, message);
  }
});

test("a number whose parts follow it is their whole, also when it names a topic", () => {
  for (const [message, count] of [
    // Seen with a real model: this one brought six questions.
    ["出 3 道关于糖酵解调节的题：一道选择题、一道判断题、一道计算题（用 ΔG=ΔG°′+RT lnQ）。", 3],
    ["出 3 道关于糖酵解调节的题，一道选择题、一道判断题、一道计算题", 3],
    ["出 5 道关于酶的题：两道选择题，其余计算题", 5],
    ["出 5 道关于酶的题，其中两道选择题", 5],
    ["出 6 道关于酶的选择题：2 道简单题、4 道难题", 6],
    ["出 4 道题（两道选择题、两道判断题）", 4],
    ["出 4 道题：两道选择题，再来两道计算题", 4],
    ["3 questions about glycolysis: one multiple-choice question, one true/false question and one calculation question", 3],
  ] as const) {
    assert.equal(requestedQuestionCount(message), count, message);
  }
});

test("a number for each of several things is counted for each of them", () => {
  for (const [message, count] of [
    ["选择题和判断题各 2 道", 4],
    ["根据讲义出题，单选、多选、判断各三道", 9],
    ["单选，多选，判断各 3 道", 9],
    ["给第一讲和第二讲各出两道题", 4],
    ["前、中、后三部分各出两道", 6],
    ["三个部分各两道题", 6],
    ["选择题和判断题各 2 道，再来 1 道计算题", 5],
    ["两道选择，两道判断", 4],
  ] as const) {
    assert.equal(requestedQuestionCount(message), count, message);
  }
});

test("a paper described by its kinds of question has as many as they are together", () => {
  for (const [message, count] of [
    // Seen with a real model: this one brought two questions.
    ["按考研生物化学的题型出题：2 道名词解释、1 道简答题、1 道论述题，范围是糖酵解的调节", 4],
    ["出 5 道名词解释", 5],
    ["出5个名词解释，2道论述", 7],
    ["3 道名词解释和 2 道实验分析", 5],
    ["10 题单选、5 题多选", 15],
    // The kind can stand in front of the number.
    ["选择题5道，填空题3道，简答题2道", 10],
    ["名词解释 5 个、简答题 3 道、论述题 1 道、实验设计题 1 道", 10],
    ["名词解释（5 个）、简答题（3 道）、论述题（1 道）", 9],
    ["单选10题，多选5题，判断5题", 20],
    ["出一套卷子：单选 10、多选 5、简答 2", 17],
    ["名词解释×3，简答×2", 5],
    ["选择题 2 道计算题 3 道", 5],
    // A whole is still a whole.
    ["10 道题：名词解释 5 道、简答 3 道、论述 2 道", 10],
    ["共 10 题：单选 5，多选 3，判断 2", 10],
    ["选择题共 10 道，其中单选 5 道，多选 5 道", 10],
    ["单选题5道、多选题5道、共10道选择题", 10],
    ["单选和多选共 5 道，判断 3 道", 8],
    ["名词解释和简答各 5 个、论述 1 个", 11],
    ["名词解释、简答、论述每种 2 道", 6],
    ["每种题型 2 道：名词解释、简答、论述", 6],
    ["2 definitions, 1 short answer question and 1 essay question", 4],
    ["3 multiple choice and 2 true/false questions", 5],
  ] as const) {
    assert.equal(requestedQuestionCount(message), count, message);
  }
});

test("a number is understood in more ways of saying it", () => {
  for (const [message, count] of [
    ["出 5 道和酶有关的题", 5],
    ["5 个关于蛋白质结构和功能的题", 5],
    ["来两道难一点的", 2],
    ["出 5 道关于竞争性抑制和非竞争性抑制的单选题", 5],
    ["考我三个", 3],
    ["来十几道题", 10],
    ["出两三道题", 3],
    ["来七八道判断题", 8],
    ["先出 2 道选择，然后 3 道判断", 5],
    ["出3道题，每道题4个选项", 3],
    ["做 20 道选择题，10 道一组", 20],
    // The app makes fifty at once; three would be an odd answer to this wish.
    ["出 300 道题", 50],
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
    "根据两个光系统出题",
    "关于两个光系统的题",
    "关于人体的三道防线出题",
    "我做了两个实验，帮我出题",
    "围绕实验 5 出题",
    "名词解释每个 3 分，简答每题 10 分",
    "选择题每题4个选项",
    "选择题 4 选 1",
    "选择题 10 分钟内做完",
    "判断题第 3 题答案不对",
    "最后两道太难了",
    "水分子进去 100 个就出来 100 个，正好抵消",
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
