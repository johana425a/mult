/**
 * Libraries an interactive figure gets from the app instead of a CDN.
 *
 * The model is told to load Chart.js, d3 and KaTeX from public CDNs. All three
 * ship with the app (`scripts/copy-figure-assets.mjs`), so a figure that uses
 * them needs no network, and a blocked or slow CDN no longer leaves it empty.
 */

const FOLDER = "/figure-kit";

interface Library {
  /** The major version the app ships. Another one keeps its own address. */
  major: string;
  /** The file for a path inside the package; "" is what a CDN serves by default. */
  file: (path: string) => string | null;
}

const LIBRARIES: Record<string, Library> = {
  katex: {
    major: "0",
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
    major: "4",
    file: (path) =>
      path === "" || /(^|\/)chart(\.umd)?(\.min)?\.js$/i.test(path)
        ? "chart.min.js"
        : null,
  },
  d3: {
    major: "7",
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
  const major = version.replace(/^[\^~v=]+/, "").split(".")[0];
  if (major && major !== "latest" && major !== library.major) return null;
  const file = library.file(path);
  return file ? `${FOLDER}/${file}` : null;
}

/**
 * Point the `<script>` and `<link>` tags of a page at the app's copies.
 *
 * `integrity` belongs to the file of the CDN, and `crossorigin` would ask for
 * permission headers a static file does not send: both would block the copy.
 */
export function withLocalLibraries(html: string, base: string): string {
  return html.replace(/<(?:script|link)\b[^>]*>/gi, (tag) => {
    const address = tag.match(/\s(?:src|href)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))/i);
    const local = address && localLibrary(address[1] ?? address[2] ?? address[3] ?? "");
    if (!address || !local) return tag;
    const attribute = address[0].trimStart().split(/\s*=/, 1)[0];
    return tag
      .replace(address[0], ` ${attribute}="${base}${local}"`)
      .replace(/\s(?:integrity|crossorigin|referrerpolicy)(?:\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+))?/gi, "");
  });
}

/** The tags for KaTeX with automatic rendering of `$…$`. */
export function katexTags(base: string): string {
  return [
    `<link rel="stylesheet" href="${base}${FOLDER}/katex.min.css">`,
    `<script defer src="${base}${FOLDER}/katex.min.js"></script>`,
    `<script defer src="${base}${FOLDER}/auto-render.min.js"></script>`,
  ].join("\n  ");
}
