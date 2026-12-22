import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";

import { ASSESSMENT_SOURCE_LABELS, FILTERABLE_SOURCES } from "@/lib/assessment-sources";

// The service gained the source `classroom` and the page did not: every answer
// from a classroom lesson showed 未知来源 and no filter found it.
test("every source the service stores has a name the learner can read", () => {
  const python = fs.readFileSync(path.join(process.cwd(), "..", "deeptutor", "core", "assessment.py"), "utf8");
  const literal = /AssessmentSource = Literal\[([\s\S]*?)\]/.exec(python)?.[1] ?? "";
  const stored = [...literal.matchAll(/"([a-z_]+)"/g)].map((match) => match[1]).sort();
  assert.ok(stored.length >= 8);
  assert.deepEqual(Object.keys(ASSESSMENT_SOURCE_LABELS).sort(), stored);
  const chinese = JSON.parse(fs.readFileSync(path.join(process.cwd(), "locales/zh/app.json"), "utf8"));
  for (const label of Object.values(ASSESSMENT_SOURCE_LABELS)) assert.match(chinese[label] ?? "", /[\u4e00-\u9fff]/, label);
});

test("classroom questions can be filtered; a review is not an origin", () => {
  assert.ok(FILTERABLE_SOURCES.includes("classroom"));
  assert.ok(!(FILTERABLE_SOURCES as string[]).includes("practice_review"));
});
