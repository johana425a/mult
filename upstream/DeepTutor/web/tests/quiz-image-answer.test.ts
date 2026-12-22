import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import path from "node:path";
import { needsJudging, ownVerdict } from "../lib/quiz-verdict";
import type { QuizQuestion } from "../lib/quiz-types";

const quizViewer = readFileSync(
  path.resolve(process.cwd(), "components/quiz/QuizViewer.tsx"),
  "utf8",
);
const blank = {
  question_id: "q_1",
  question: "丙酮酸脱氢酶的辅基是？",
  question_type: "fill_in_blank",
  correct_answer: "TPP",
  explanation: "",
} as unknown as QuizQuestion;

test("fill-in-the-blank questions expose the existing image answer flow", () => {
  assert.equal(needsJudging(blank), true);
  assert.match(quizViewer, /const canAttachImage = q \? needsJudging\(q\) : false;?/);
  assert.match(quizViewer, /\{canAttachImage && \(/);
  assert.match(
    quizViewer,
    /if \(canAttachImage && ans\.images\.length > 0\) return false;?/,
  );
});

test("image-only fill-in-the-blank submissions wait for AI judgment", () => {
  assert.equal(ownVerdict(blank, ""), "ungraded");
  assert.equal(ownVerdict(blank, "tpp"), "correct");
});
