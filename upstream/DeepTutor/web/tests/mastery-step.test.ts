import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import path from "node:path";
import test from "node:test";

import { STEP_LABELS, stepLabel } from "../lib/mastery-step";

const read = (file: string) => readFileSync(path.resolve(process.cwd(), file), "utf8");
const catalogue = (language: string) =>
  JSON.parse(read(`locales/${language}/app.json`)) as Record<string, string>;
const CHINESE = /[\u4e00-\u9fff]/;

test("every step the server can name has a label in the reader's language", () => {
  const server = read("../deeptutor/learning/control_plane.py");
  const states = server.match(/INTENT_BY_STATE = \{([^}]+)\}/)?.[1] ?? "";
  const ids = [...states.matchAll(/"(\w+)":/g)].map((match) => match[1]);
  assert.ok(ids.length > 5);
  assert.deepEqual(Object.keys(STEP_LABELS).sort(), ids.sort());
  const [en, zh] = [catalogue("en"), catalogue("zh")];
  for (const id of ids) {
    assert.ok(en[STEP_LABELS[id]] && !CHINESE.test(en[STEP_LABELS[id]]), id);
    assert.ok(CHINESE.test(zh[STEP_LABELS[id]] ?? ""), id);
  }
  assert.equal(stepLabel(undefined, (key) => key), "");
});

test("the study header and the memory page write no language of their own", () => {
  const study = read("components/space/learning/MasteryStudy.tsx");
  const header = study.slice(study.indexOf("<header"), study.indexOf("</header>"));
  assert.ok(header.length > 0);
  assert.doesNotMatch(header, CHINESE);
  assert.doesNotMatch(header, /control\?*\.intent/);
  assert.doesNotMatch(read("components/memory/MemorySection.tsx"), /label: "[^"]*[\u4e00-\u9fff]|: "[\u4e00-\u9fff]/);
});
