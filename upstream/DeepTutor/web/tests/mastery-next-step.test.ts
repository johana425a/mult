import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import path from "node:path";
import test from "node:test";

import { NEXT_LABELS } from "../components/space/learning/next-step-copy";
import { learningSession } from "../lib/mastery-mode";

const read = (file: string) => readFileSync(path.resolve(process.cwd(), file), "utf8");

test("every next step of the engine has words for the learner", () => {
  const policy = read("../deeptutor/learning/policy.py");
  const actions = new Set(
    [...policy.matchAll(/action\s*=\s*"(\w+)"/g)].map((match) => match[1]),
  );
  // The step for an objective that is not learned yet is chosen in branches.
  for (const action of ["teach", "probe", "assess", "practice"]) {
    assert.ok(policy.includes(`"${action}"`), action);
    actions.add(action);
  }
  assert.ok(actions.has("learn") && actions.has("answer_pending"));
  for (const action of actions) {
    assert.ok(NEXT_LABELS[action]?.zh && NEXT_LABELS[action]?.en, action);
  }
});

test("learning goes on in a conversation that teaches, never in the outline's", () => {
  const session = (session_id: string, mastery_session_mode?: string) => ({ session_id, mastery_session_mode });
  assert.equal(learningSession([session("o", "outline"), session("s", "study"), session("r", "review")])?.session_id, "s");
  assert.equal(learningSession([session("old", "")])?.session_id, "old");
  // Only the outline exists: the page opens a new conversation instead.
  assert.equal(learningSession([session("o", "outline")]), undefined);
  assert.ok(read("app/(workspace)/learning/mastery/[pathId]/page.tsx").includes("learningSession(sessions)"));
});

test("the page never shows the reason that is written for the tutor", () => {
  const page = read("app/(workspace)/learning/mastery/[pathId]/page.tsx");
  assert.equal(page.includes("next.reason,"), false);
});
