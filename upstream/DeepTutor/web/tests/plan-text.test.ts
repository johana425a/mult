import assert from "node:assert/strict";
import test from "node:test";

import { planText } from "../lib/plan-text";

const QUIZ = {
  analysis: "由易到难。",
  templates: [
    { question_id: "q_1", topic: "糖酵解的场所", question_type: "choice", difficulty: "easy" },
    { question_id: "q_2", topic: "柠檬酸循环的场所", question_type: "choice", difficulty: "easy" },
  ],
};

test("a quiz plan reads as its sentence and topics", () => {
  const expected = "由易到难。\n\n- 糖酵解的场所\n- 柠檬酸循环的场所";
  const json = JSON.stringify(QUIZ);
  for (const raw of [json, `\`\`PLAN\`\`\n${json}`, `\`\`\`json\n${json}\n\`\`\``, JSON.stringify({ plan: QUIZ })]) {
    assert.equal(planText(raw), expected);
  }
});

test("a research outline shows each part with what it covers", () => {
  const raw = JSON.stringify({ sub_topics: [{ title: "支持证据", overview: "双层膜和环状 DNA。" }] });
  assert.equal(planText(raw), "- 支持证据\n  双层膜和环状 DNA。");
});

test("a plan that is still being written shows no JSON", () => {
  const json = JSON.stringify(QUIZ);
  for (const length of [1, 2, 15, 60, json.length - 1]) {
    assert.equal(planText(json.slice(0, length)), "", String(length));
  }
});

test("ordinary text stays as it is", () => {
  for (const text of ["先查资料，再出题。", "[1] 见教材第三章", "{注意} 这是一句话", ""]) {
    assert.equal(planText(text), text);
  }
});
