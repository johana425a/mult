import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import path from "node:path";

/** Everything the planner may call a part has a name the reader understands. */
test("no role or variant of the planner reaches the reader as an identifier", () => {
  const root = process.cwd();
  const read = (...parts: string[]) => readFileSync(path.join(root, ...parts), "utf8");
  const nav = read("app", "(workspace)", "learning", "books", "components", "PageOutlineNav.tsx");
  const labels = new Map(
    [...nav.slice(nav.indexOf("PART_LABEL_EN")).split("};")[0].matchAll(/^\s+(\w+): "([^"]+)"/gm)].map((m) => [m[1], m[2]]),
  );
  const planner = read("..", "deeptutor", "book", "agents", "page_planner.py");
  const callout = read("..", "deeptutor", "book", "blocks", "callout.py");
  const names = [
    ...[...planner.matchAll(/"(?:role|variant)": "(\w+)"/g)].map((m) => m[1]),
    ...[...callout.matchAll(/^\s+"(\w+)": \("/gm)].map((m) => m[1]),
  ];
  assert.ok(names.length > 10);
  const zh = JSON.parse(read("locales", "zh", "app.json")) as Record<string, string>;
  for (const name of new Set(names)) {
    const label = labels.get(name);
    assert.ok(label, `${name} has no label`);
    assert.match(zh[label] ?? "", /[\u4e00-\u9fff]/, label);
  }
});
