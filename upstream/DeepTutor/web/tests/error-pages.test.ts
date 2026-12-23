import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";

const app = path.join(process.cwd(), "app");
const read = (file: string) => fs.readFileSync(path.join(app, file), "utf8");

/** The folders whose layout holds the way out of a page: the sidebar or the settings list. */
const frames = [
  ".",
  "(settings)/settings",
  ...fs
    .readdirSync(app, { withFileTypes: true })
    .filter(entry => entry.isDirectory() && entry.name.startsWith("("))
    .map(entry => entry.name),
];

test("every frame of the app has its own page for a fault, so its way out stays (ADR 0066)", () => {
  assert.ok(frames.length >= 7);
  for (const frame of frames) {
    const source = read(`${frame}/error.tsx`);
    assert.match(source, /^"use client";/, `${frame}: Next takes only a client component`);
    assert.match(source, /components\/common\/PageFault/, frame);
  }
});

test("the last page brings its own words and never shows the raw error", () => {
  const source = read("global-error.tsx");
  assert.match(source, /<html lang=\{language\}>/);
  assert.doesNotMatch(source, /useTranslation|error\.message/);
});

test("no helper around the page can take the page down", () => {
  const body = read("layout.tsx").split("<AppShellProvider>")[1].split("</AppShellProvider>")[0];
  const helpers = [...body.matchAll(/<([A-Z]\w+) \/>/g)].map(([tag]) => tag);
  assert.ok(helpers.length >= 7);
  for (const helper of helpers) {
    assert.match(body, new RegExp(`<PartBoundary part="[^"]+" fallback=\\{null\\}>${helper}</PartBoundary>`), helper);
  }
});
