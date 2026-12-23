/**
 * Libraries an interactive figure gets from the app instead of a CDN.
 *
 * The model is told to load Chart.js, d3, three.js and KaTeX from public CDNs.
 * All of them ship with the app (`scripts/copy-figure-assets.mjs`), so a figure
 * that uses them needs no network, and a blocked or slow CDN no longer leaves it
 * empty.
 */

import THREE_ADDONS from "./three-addons.json";

const FOLDER = "/figure-kit";

interface Library {
  /** The versions the app's copy stands for. Another one keeps its own address. */
  version: string;
  /** The file for a path inside the package; "" is what a CDN serves by default. */
  file: (path: string) => string | null;
}

/** Its interface changes with every minor version, and the add-ons with it. */
const THREE: Library = {
  version: "0.160",
  file: (path) => {
    if (/^(build\/)?three\.module(\.min)?\.js$/.test(path)) {
      return "three/three.module.min.js";
    }
    const addon = path.match(/^examples\/jsm\/(.+)$/)?.[1];
    return addon && THREE_ADDONS.includes(addon) ? `three/addons/${addon}` : null;
  },
};

const LIBRARIES: Record<string, Library> = {
  three: THREE,
  "three.js": THREE,
  katex: {
    version: "0",
    file: (path) =>
      /(^|\/)auto-render(\.min)?\.js$/.test(path)
        ? "auto-render.min.js"
        : /(^|\/)mhchem(\.min)?\.js$/.test(path)
        ? "mhchem.min.js"
        : /(^|\/)katex(\.min)?\.css$/.test(path)
          ? "katex.min.css"
          : path === "" || /(^|\/)katex(\.min)?\.js$/.test(path)
            ? "katex.min.js"
            : null,
  },
  "chart.js": {
    version: "4",
    file: (path) =>
      path === "" || /(^|\/)chart(\.umd)?(\.min)?\.js$/i.test(path)
        ? "chart.min.js"
        : null,
  },
  d3: {
    version: "7",
    file: (path) =>
      path === "" || /(^|\/)d3(\.min)?\.js$/.test(path) ? "d3.min.js" : null,
  },
};

/** Name, version and path of a package file on one of the CDNs a model uses. */
function packageOf(url: URL): [name: string, version: string, path: string] | null {
  const host = url.hostname.toLowerCase();
  // Newer browsers write the ^ of a version range as %5E.
  const path = url.pathname.replace(/%40/g, "@").replace(/%5E/gi, "^");
  if (host === "d3js.org") {
    const found = path.match(/^\/d3\.v(\d+)(?:\.min)?\.js$/);
    return found ? ["d3", found[1], "d3.min.js"] : null;
  }
  const found =
    host === "cdnjs.cloudflare.com"
      ? path.match(/^\/ajax\/libs\/([^/]+)\/([^/]+)\/(.+)$/)
      : host === "unpkg.com"
        ? path.match(/^\/([^/@]+)(?:@([^/]+))?(?:\/(.*))?$/)
        : host.endsWith("jsdelivr.net")
          ? path.match(/^\/npm\/([^/@]+)(?:@([^/]+))?(?:\/(.*))?$/)
          : null;
  return found
    ? [found[1].toLowerCase(), found[2] ?? "", found[3] ?? ""]
    : null;
}

/** The app's own copy of a CDN file, or null when it ships none that fits. */
export function localLibrary(address: string): string | null {
  let url: URL;
  try {
    url = new URL(address.trim(), "https://none.invalid");
  } catch {
    return null;
  }
  const [name, version, path] = packageOf(url) ?? ["", "", ""];
  const library = Object.hasOwn(LIBRARIES, name) ? LIBRARIES[name] : null;
  if (!library) return null;
  const wanted = version.replace(/^[\^~v=]+/, "");
  if (wanted && wanted !== "latest" && !`${wanted}.`.startsWith(`${library.version}.`)) return null;
  const file = library.file(path);
  return file ? `${FOLDER}/${file}` : null;
}

/**
 * Point the modules of a page at the app's copies. Their addresses stand in an
 * import map or behind `from`, not in a tag.
 *
 * An import map names the add-ons of three.js as one folder. Those that the app
 * ships get an entry of their own, which wins over the folder. The others still
 * come from the CDN, and find the same three.js.
 */
function withLocalModules(html: string, base: string): string {
  return html
    .replace(/"([^"\n]+\/)"\s*:\s*"(https:\/\/[^"\n]+\/)"/g, (folder, key: string, url: string) =>
      [
        folder,
        ...THREE_ADDONS.filter((name) => html.includes(key + name) && localLibrary(url + name)).map(
          (name) => `"${key}${name}": "${url}${name}"`,
        ),
      ].join(", "),
    )
    .replace(/(["'])(https:\/\/[^"'\s]+)\1/g, (quoted, quote: string, url: string) => {
      const local = localLibrary(url);
      return local ? `${quote}${base}${local}${quote}` : quoted;
    });
}

/**
 * Point the libraries of a page at the app's copies.
 *
 * `integrity` belongs to the file of the CDN, and `crossorigin` would ask for
 * permission a script tag does not need: both could block the copy.
 */
export function withLocalLibraries(html: string, base: string): string {
  const page = html.replace(/<(?:script|link)\b[^>]*>/gi, (tag) => {
    const address = tag.match(/\s(?:src|href)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))/i);
    const local = address && localLibrary(address[1] ?? address[2] ?? address[3] ?? "");
    if (!address || !local) return tag;
    const attribute = address[0].trimStart().split(/\s*=/, 1)[0];
    return tag
      .replace(address[0], ` ${attribute}="${base}${local}"`)
      .replace(/\s(?:integrity|crossorigin|referrerpolicy)(?:\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+))?/gi, "");
  });
  return withLocalModules(page, base);
}

/** The tags for KaTeX with automatic rendering of `$…$`. */
export function katexTags(base: string): string {
  return [
    `<link rel="stylesheet" href="${base}${FOLDER}/katex.min.css">`,
    `<script defer src="${base}${FOLDER}/katex.min.js"></script>`,
    `<script defer src="${base}${FOLDER}/auto-render.min.js"></script>`,
  ].join("\n  ");
}
