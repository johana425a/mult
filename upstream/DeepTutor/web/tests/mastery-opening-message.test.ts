import test from "node:test";
import assert from "node:assert/strict";

import { hasChosenMaterials, masteryOpeningMessage } from "../lib/mastery-mode";

const say = (key: string) => key;

test("the opening message speaks of chosen materials only when there are some", () => {
  // The goal's own wording is stored as a source; it is not material the learner chose.
  for (const topic of [null, undefined, {}, { sources: [] }, { sources: [{ kind: "goal" }] }]) {
    assert.equal(hasChosenMaterials(topic), false);
  }
  assert.equal(hasChosenMaterials({ sources: [{ kind: "goal" }, { kind: "file" }] }), true);
  assert.match(masteryOpeningMessage("outline", say, { hasMaterials: true }), /materials I chose/);
  assert.doesNotMatch(masteryOpeningMessage("outline", say, { hasMaterials: false }), /materials/);
  assert.doesNotMatch(masteryOpeningMessage("outline", say), /materials/);
});

test("a review of one point names it, in the language of the screen", () => {
  const spoken = masteryOpeningMessage(
    "review",
    (key, vars) => key.replace("{{name}}", String(vars?.name)),
    { objective: "Km", dueTitles: ["another point"] },
  );
  assert.equal(spoken, 'Quiz me on "Km". Start with one multiple-choice question.');
  assert.match(masteryOpeningMessage("review", say), /already learned/);
});
