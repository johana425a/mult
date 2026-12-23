import fs from "node:fs";
import path from "node:path";
import { afterEach, expect, it } from "vitest";

// The Glass theme draws its cards with six percent of white. A menu or a dialog
// on such a ground shows the text below it, one line over the other.
const css = fs.readFileSync(path.resolve(process.cwd(), "app/globals.css"), "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
const rule = [...css.matchAll(/([^{}]+)\{\s*background-color: var\(--popover\);\s*\}/g)]
  .map((found) => found[1].trim())
  .find((selector) => selector.startsWith(".theme-glass"));

afterEach(() => {
  document.documentElement.className = "";
  document.body.innerHTML = "";
});

it("gives what floats above the page the ground of a popover in the Glass theme", () => {
  document.documentElement.className = "dark theme-glass";
  document.body.innerHTML = `
    <div id="menu" class="absolute right-1 bg-[var(--card)]"></div>
    <div id="head" class="sticky top-0 bg-[var(--card)]/95"></div>
    <div class="fixed inset-0 bg-[var(--overlay)]">
      <div id="dialog" class="w-full bg-[var(--card)]"><div id="inside" class="bg-[var(--card)]"></div></div>
    </div>
    <div id="card" class="rounded-xl bg-[var(--card)]"></div>
    <button id="button" class="absolute hover:bg-[var(--card)]"></button>`;
  const covered = () => [...document.querySelectorAll("[id]")].filter((element) => element.matches(rule!)).map((element) => element.id);
  expect(rule).toBeTruthy();
  expect(covered()).toEqual(["menu", "head", "dialog"]);
  document.documentElement.className = "dark";
  expect(covered()).toEqual([]);
});
