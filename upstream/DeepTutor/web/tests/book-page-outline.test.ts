import test from "node:test";
import assert from "node:assert/strict";
import { shortLabel } from "../app/(workspace)/learning/books/components/PageOutlineNav";
import zh from "../locales/zh/app.json";

const t = (key: string) => (zh as Record<string, string>)[key] ?? key;
const label = (params: Record<string, unknown>, payload: Record<string, unknown> = {}, title = "") =>
  shortLabel({ title, params, payload }, "文本", t);

test("the outline of a book page never shows the planner's own words", () => {
  assert.equal(label({ role: "remediation" }), "文本 · 补充讲解");
  assert.equal(label({ variant: "common_pitfall" }, { label: "常见误区" }), "常见误区");
  assert.equal(label({ role: "formal_proof" }), "文本 · 推导");
  assert.equal(label({ role: "something_new" }), "文本");
  assert.equal(label({ focus: "场所", role: "core" }), "场所");
  assert.equal(label({ focus: "场所" }, {}, "在哪里"), "在哪里");
});
