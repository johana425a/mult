import assert from "node:assert/strict";
import test from "node:test";

import { practiceAnswer, practiceAnswerText } from "../lib/practice-content";
import {
  isPaused,
  optionMark,
  takesSeveralOptions,
  truthWord,
} from "../lib/question-bank-answers";

const t = (key: string) => ({ True: "对", False: "错" })[key] ?? key;

test("every right option is marked, and each pick is right or wrong on its own", () => {
  const entry = {
    right_options: ["A", "C"],
    picked_options: ["A", "B"],
    result: "incorrect" as const,
    is_correct: false,
  };
  assert.deepEqual(optionMark(entry, "A"), { right: true, picked: true, wrong: false });
  assert.deepEqual(optionMark(entry, "B"), { right: false, picked: true, wrong: true });
  assert.deepEqual(optionMark(entry, "C"), { right: true, picked: false, wrong: false });
  assert.deepEqual(optionMark(entry, "D"), { right: false, picked: false, wrong: false });
});

test("without a readable key a pick is called wrong only when the answer was graded so", () => {
  const entry = { right_options: [], picked_options: ["B"], is_correct: false };
  assert.equal(optionMark({ ...entry, result: "incorrect" }, "B").wrong, true);
  assert.equal(optionMark({ ...entry, result: "ungraded" }, "B").wrong, false);
  assert.equal(optionMark({ ...entry, result: "voided" }, "B").wrong, false);
});

test("a question with several right options takes several, whatever its type says", () => {
  assert.equal(takesSeveralOptions({ question_type: "multi_choice", right_options: ["A"] }), true);
  assert.equal(
    takesSeveralOptions({ question_type: "single_choice", right_options: ["A", "C"] }),
    true,
  );
  assert.equal(takesSeveralOptions({ question_type: "single_choice", right_options: ["A"] }), false);
});

test("true and false follow the interface language, other answers stay as they are", () => {
  assert.equal(truthWord("concept", "true"), "True");
  assert.equal(truthWord("true_false", "错误"), "False");
  assert.equal(truthWord("short_answer", "true"), null);
  assert.equal(truthWord("true_false", "也许"), null);
  assert.equal(practiceAnswer({ question_type: "concept" }, "false", [], t), "错");
  assert.equal(practiceAnswer({ question_type: "short_answer" }, "false", [], t), "false");
});

test("the reference names each right option with its wording", () => {
  const options = { A: "甲", B: "乙", C: "丙" };
  assert.equal(
    practiceAnswerText({ correct_answer: "AC", options, right_options: ["A", "C"] }, t),
    "**A** 甲\n\n**C** 丙",
  );
  // Nothing readable: the saved text itself is shown.
  assert.equal(practiceAnswerText({ correct_answer: "见课本", options }, t), "见课本");
  // Markdown would join the lines of a program into one.
  assert.equal(
    practiceAnswerText({ question_type: "coding", correct_answer: "a = 1\nb = 2" }, t),
    "```python\na = 1\nb = 2\n```",
  );
});

test("only a question marked resolved is out of the reviews", () => {
  // Every right answer is stored as resolved too, and that one comes back.
  assert.equal(isPaused({ resolved: true, is_correct: true, practice: null }), false);
  assert.equal(isPaused({ resolved: true, is_correct: false, practice: null }), true);
  assert.equal(isPaused({ resolved: false, is_correct: false, practice: null }), false);
  const practice = {
    is_mistake: 1,
    due_at: 0,
    review_count: 2,
    last_answer: null,
    last_rating: null,
  };
  assert.equal(isPaused({ resolved: true, is_correct: true, practice }), false);
  assert.equal(
    isPaused({ resolved: true, is_correct: true, practice: { ...practice, paused: 1 } }),
    true,
  );
});
