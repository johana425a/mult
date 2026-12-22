import assert from "node:assert/strict";
import test from "node:test";

import {
  buildResearchWSConfig,
  defaultResearchConfig,
  normalizeResearchConfig,
} from "../lib/research-types";

test("a research request can be sent without touching the settings", () => {
  assert.deepEqual(buildResearchWSConfig(defaultResearchConfig()), {
    mode: "report",
    depth: "standard",
  });
});

test("settings stored empty by an older version become usable ones", () => {
  for (const raw of [undefined, {}, { mode: "", depth: "" }, { mode: "essay", depth: 3 }]) {
    assert.deepEqual(normalizeResearchConfig(raw), defaultResearchConfig());
  }
});

test("a chosen depth keeps its own numbers after a reload", () => {
  const chosen = { mode: "comparison", depth: "manual", manual_subtopics: 4, manual_max_iterations: 6 };
  assert.deepEqual(normalizeResearchConfig(chosen), chosen);
  assert.deepEqual(
    normalizeResearchConfig({ ...chosen, manual_subtopics: 0, manual_max_iterations: "6" }),
    { mode: "comparison", depth: "manual" },
  );
});
