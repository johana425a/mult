import test from "node:test";
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { readFileSync } from "node:fs";
import path from "node:path";

import { localLibrary, withLocalLibraries } from "../lib/figure-kit";
import { prepareIframeHtml } from "../lib/iframe-html";
import threeAddons from "../lib/three-addons.json";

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
    ["https://unpkg.com/three@0.160.0/build/three.module.js", "three/three.module.min.js"],
    ["https://cdnjs.cloudflare.com/ajax/libs/three.js/0.160.0/three.module.min.js", "three/three.module.min.js"],
    ["https://cdn.jsdelivr.net/npm/three@0.160/examples/jsm/controls/OrbitControls.js", "three/addons/controls/OrbitControls.js"],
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
    "https://unpkg.com/three@0.152.2/build/three.module.js",
    "https://unpkg.com/three@0.16.0/build/three.module.js",
    "https://unpkg.com/three@0.160.0/build/three.min.js",
    "https://unpkg.com/three@0.160.0/examples/jsm/loaders/GLTFLoader.js",
    "https://unpkg.com/three@0.160.0/examples/jsm/",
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

test("a page with a three-dimensional model takes three.js and its add-ons from the app", () => {
  const cdn = "https://unpkg.com/three@0.160.0";
  const page = (use: string) =>
    withLocalLibraries(
      `<script type="importmap">{"imports": {"three": "${cdn}/build/three.module.js", "three/addons/": "${cdn}/examples/jsm/"}}</script>
<script type="module">import * as THREE from 'three'; import { X } from '${use}';</script>`,
      APP,
    );
  const imports = (html: string) => JSON.parse(html.match(/importmap">(.*?)<\/script>/)![1]).imports;
  const orbit = "three/addons/controls/OrbitControls.js";
  assert.deepEqual(imports(page(orbit)), {
    three: `${APP}/figure-kit/three/three.module.min.js`,
    "three/addons/": `${cdn}/examples/jsm/`,
    [orbit]: `${APP}/figure-kit/${orbit}`,
  });
  // An add-on that the app does not ship still comes from the CDN.
  assert.deepEqual(imports(page("three/addons/loaders/GLTFLoader.js")), {
    three: `${APP}/figure-kit/three/three.module.min.js`,
    "three/addons/": `${cdn}/examples/jsm/`,
  });
  // Written out in the import, without an import map.
  assert.equal(
    withLocalLibraries(`<script type="module">import * as THREE from '${cdn}/build/three.module.js';</script>`, APP),
    `<script type="module">import * as THREE from '${APP}/figure-kit/three/three.module.min.js';</script>`,
  );
  // Another version keeps all of its files, or its add-ons would not fit.
  const other = page(orbit).replaceAll(`${APP}/figure-kit/three/three.module.min.js`, `${cdn}/build/three.module.js`).replaceAll("0.160.0", "0.170.0");
  assert.equal(withLocalLibraries(other, APP), other);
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
  // A module of an add-on that is missing would leave the whole page empty.
  for (const addon of threeAddons) {
    const folder = path.posix.dirname(addon);
    for (const [, neighbour] of kit(`three/addons/${addon}`).matchAll(/from\s*['"](\.[^'"]+)['"]/g)) {
      assert.ok(threeAddons.includes(path.posix.join(folder, neighbour)), `${addon} needs ${neighbour}`);
    }
  }
  assert.match(kit("three/three.module.min.js"), /export\{/);
  assert.match(kit("three/LICENSE"), /MIT/);
  for (const [name, global] of [["chart.min.js", "Chart"], ["d3.min.js", "d3"], ["katex.min.js", "katex"], ["auto-render.min.js", "renderMathInElement"], ["mhchem.min.js", "mhchem"]]) {
    assert.ok(kit(name).includes(global), name);
    assert.doesNotMatch(kit(name), /sourceMappingURL/);
  }
});
