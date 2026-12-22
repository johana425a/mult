import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import { createRequire } from "node:module";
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

const load = createRequire(path.resolve("package.json"));

// Tailwind drops a class it cannot resolve without a word. `bg-[var(--muted)]/40`
// was one of 1,200 such places: no scrim behind dialogs, no hover on rows.
test("every tint of a theme colour gets a rule", async () => {
  const sources = (dir: string): string[] =>
    fs.readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
      const file = path.join(dir, entry.name);
      if (entry.isDirectory()) return entry.name === "node_modules" ? [] : sources(file);
      return /\.tsx?$/.test(entry.name) ? [fs.readFileSync(file, "utf8")] : [];
    });
  const text = ["app", "components", "context", "features", "hooks", "lib", "shared"]
    .flatMap(sources)
    .join("\n");
  const tints = [
    ...new Set(
      [...text.matchAll(/[a-z]+(?:-[a-z]+)*-\[var\(--[\w-]+\)\]\/(?:\[[\d.]+\]|\d+)/g)].map(
        (match) => match[0],
      ),
    ),
  ];
  assert.ok(tints.length > 100);

  const { css } = await load("postcss")([
    load("tailwindcss")({
      ...load("./tailwind.config.js"),
      content: [{ raw: tints.join(" "), extension: "html" }],
    }),
  ]).process("@tailwind utilities", { from: undefined });
  const escaped = (name: string) => name.replace(/[[\]()/.]/g, "\\$&");
  assert.deepEqual(tints.filter((name) => !css.includes(`.${escaped(name)}`)), []);
});

// `@apply` with a theme colour copies the colour with its opacity placeholder
// in it, and the browser drops that line: every plain border took the colour
// of the text.
test("no style sheet keeps an opacity placeholder", async () => {
  for (const name of fs.readdirSync("app").filter((file) => file.endsWith(".css"))) {
    const { css } = await load("postcss")([
      load("tailwindcss")({ ...load("./tailwind.config.js"), content: [{ raw: "", extension: "html" }] }),
    ]).process(fs.readFileSync(path.join("app", name), "utf8"), { from: undefined });
    assert.doesNotMatch(css, /<alpha-value>/, name);
  }
});
