import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";

// A class that is named only in a folder Tailwind does not read gets no rule,
// and nothing reports it: the reader's tables ran together in one line and its
// lists had no bullets, because `lib/` was not in the list.
const NOT_DRAWN = new Set([
  "contracts", "eslint", "locales", "node_modules", "public", "scripts", "tests", "types", "vendor",
]);

test("every folder that can name a class is read when the styles are built", () => {
  const config = fs.readFileSync("tailwind.config.js", "utf8");
  const holdsSource = (dir: string): boolean =>
    fs.readdirSync(dir, { withFileTypes: true }).some((entry) =>
      entry.isDirectory()
        ? entry.name !== "node_modules" && holdsSource(path.join(dir, entry.name))
        : /\.tsx?$/.test(entry.name) && !entry.name.endsWith(".d.ts"),
    );
  const folders = fs
    .readdirSync(".", { withFileTypes: true })
    .filter((entry) => entry.isDirectory() && !/^\.|^(dist|out|build|coverage)$/.test(entry.name))
    .map((entry) => entry.name)
    .filter((name) => !NOT_DRAWN.has(name) && holdsSource(name));
  assert.ok(folders.includes("components") && folders.includes("lib"));
  assert.deepEqual(folders.filter((name) => !config.includes(`'./${name}/**/*.`)), []);
});
