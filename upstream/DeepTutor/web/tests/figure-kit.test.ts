import test from "node:test";
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { readFileSync } from "node:fs";
import path from "node:path";

import { localLibrary, withLocalLibraries } from "../lib/figure-kit";
import { prepareIframeHtml } from "../lib/iframe-html";

const APP = "http://127.0.0.1:3792";

test("the libraries the app ships come from the app", () => {
  for (const [address, file] of [
    ["https://cdn.jsdelivr.net/npm/chart.js", "chart.min.js"],
    ["https://cdn.jsdelivr.net/npm/chart.js@4.4.1/dist/chart.umd.min.js", "chart.min.js"],
    // Not a file of version 4: the CDN answers 404, the figure stayed empty.
    ["https://cdn.jsdelivr.net/npm/chart.js@4/dist/chart.min.js", "chart.min.js"],
    ["https://cdnjs.cloudflare.com/ajax/libs/Chart.js/4.4.0/chart.umd.js", "chart.min.js"],
    ["//unpkg.com/d3@^7", "d3.min.js"],
    ["https://unpkg.com/d3@%5E7", "d3.min.js"],
    ["https://d3js.org/d3.v7.min.js", "d3.min.js"],
    ["https://fastly.jsdelivr.net/npm/katex@0.16.9/dist/katex.min.css", "katex.min.css"],
    ["https://unpkg.com/katex@latest/dist/contrib/auto-render.min.js", "auto-render.min.js"],
    ["https://cdn.jsdelivr.net/npm/katex@0.16.9/dist/contrib/mhchem.min.js", "mhchem.min.js"],
  ] as const) {
    assert.equal(localLibrary(address), `/figure-kit/${file}`, address);
  }
});

test("another version, another package or a module keeps its own address", () => {
  for (const address of [
    "https://cdn.jsdelivr.net/npm/chart.js@3.9.1/dist/chart.min.js",
    "https://d3js.org/d3.v5.min.js",
    "https://cdn.jsdelivr.net/npm/d3@7/+esm",
    "https://cdn.jsdelivr.net/npm/chartjs-plugin-annotation@3",
    "https://cdn.jsdelivr.net/npm/d3-sankey@0.12",
    "https://example.com/npm/chart.js",
    "./chart.js",
    "https://unpkg.com/constructor",
    "not a url at %%%",
  ]) {
    assert.equal(localLibrary(address), null, address);
  }
});

test("a rewritten tag drops what belonged to the CDN's file", () => {
  assert.equal(
    withLocalLibraries(
      `<script defer integrity="sha384-x" src='https://cdn.jsdelivr.net/npm/d3@7' crossorigin="anonymous" crossorigin></script><script src="mine.js" crossorigin></script>`,
      APP,
    ),
    `<script defer src="${APP}/figure-kit/d3.min.js"></script><script src="mine.js" crossorigin></script>`,
  );
});

test("a prepared page asks no CDN for formulas and reports a failed download first", () => {
  const page = prepareIframeHtml(
    `<!DOCTYPE html><html><head><title>x</title><script src="https://cdn.example.com/three.js"></script></head><body>$K_m$</body></html>`,
    APP,
  );
  assert.doesNotMatch(page, /jsdelivr/);
  assert.match(page, /figure-kit\/katex\.min\.js/);
  assert.ok(page.indexOf("data-dt-missing") < page.indexOf("three.js"));
});

test("a page that links KaTeX without using it still gets its formulas drawn", () => {
  const link = '<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/katex@0.16.9/dist/katex.min.css">';
  const own = "<script>renderMathInElement(document.body)</script>";
  const page = (head: string) => prepareIframeHtml(`<html><head>${head}</head><body>$x$</body></html>`, APP);
  assert.match(page(link), /data-katex-init/);
  assert.doesNotMatch(page(link + own), /data-katex-init/);
});

test("the build publishes the libraries with the fonts inside the sheet", () => {
  const root = process.cwd();
  const run = spawnSync(process.execPath, ["scripts/copy-figure-assets.mjs"], { cwd: root, encoding: "utf8" });
  assert.equal(run.status, 0, run.stderr);
  const kit = (name: string) => readFileSync(path.join(root, "public", "figure-kit", name), "utf8");
  // A page without an origin may not load font files from the app.
  assert.doesNotMatch(kit("katex.min.css"), /url\((?!data:font\/woff2)/);
  for (const [name, global] of [["chart.min.js", "Chart"], ["d3.min.js", "d3"], ["katex.min.js", "katex"], ["auto-render.min.js", "renderMathInElement"], ["mhchem.min.js", "mhchem"]]) {
    assert.ok(kit(name).includes(global), name);
    assert.doesNotMatch(kit(name), /sourceMappingURL/);
  }
});
