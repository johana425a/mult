import { mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const webRoot = path.resolve(
  path.dirname(fileURLToPath(import.meta.url)),
  "..",
);
/** Named in lib/figure-kit.ts and in OpenMAIC's lib/utils/app-libraries.ts, which point interactive pages here. */
const targetDir = path.join(webRoot, "public", "figure-kit");

const THREE_ADDONS = JSON.parse(
  readFileSync(path.join(webRoot, "lib", "three-addons.json"), "utf8"),
);

const FILES = {
  "katex.min.js": "katex/dist/katex.min.js",
  "mhchem.min.js": "katex/dist/contrib/mhchem.min.js",
  "auto-render.min.js": "katex/dist/contrib/auto-render.min.js",
  "chart.min.js": "chart.js/dist/chart.umd.min.js",
  "d3.min.js": "d3/dist/d3.min.js",
  "three/LICENSE": "three/LICENSE",
  "three/three.module.min.js": "three/build/three.module.min.js",
  ...Object.fromEntries(
    THREE_ADDONS.map((name) => [`three/addons/${name}`, `three/examples/jsm/${name}`]),
  ),
};

function source(name) {
  const file = path.join(webRoot, "node_modules", ...name.split("/"));
  try {
    return readFileSync(file);
  } catch {
    throw new Error(`Missing figure library ${file}. Run npm install first.`);
  }
}

/**
 * The KaTeX sheet with its fonts inside.
 *
 * A figure runs in a sandboxed frame without an origin, and a browser does not
 * let such a page load font files from the app.
 */
function katexSheet() {
  return source("katex/dist/katex.min.css")
    .toString("utf8")
    .replace(
      /url\((fonts\/[\w-]+\.woff2)\) format\("woff2"\)(?:,url\([^)]*\) format\("\w+"\))*/g,
      (_all, font) =>
        `url(data:font/woff2;base64,${source(`katex/dist/${font}`).toString("base64")}) format("woff2")`,
    );
}

/** Put the libraries that figures use into Next's public asset tree. */
export function copyFigureAssets() {
  rmSync(targetDir, { recursive: true, force: true });
  for (const [name, from] of Object.entries(FILES)) {
    // The source maps stay behind, so the pointers to them go too.
    const code = source(from).toString("utf8").replace(/\n?\/\/# sourceMappingURL=.*\s*$/, "\n");
    const target = path.join(targetDir, name);
    mkdirSync(path.dirname(target), { recursive: true });
    writeFileSync(target, code);
  }
  writeFileSync(path.join(targetDir, "katex.min.css"), katexSheet());
}

if (import.meta.url === pathToFileURL(process.argv[1] ?? "").href) {
  copyFigureAssets();
}
