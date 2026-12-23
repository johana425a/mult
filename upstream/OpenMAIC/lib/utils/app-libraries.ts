/**
 * Libraries of interactive pages that ship with the desktop app.
 *
 * The generator gives every interactive page KaTeX, and every three-dimensional
 * page three.js, from a public CDN. In the desktop app the same files come with
 * the interface (`figure-kit`, filled by DeepTutor's
 * web/scripts/copy-figure-assets.mjs), so a page needs no network: a slow or
 * blocked CDN neither leaves formulas as raw LaTeX nor a model page empty. A
 * page that is open in a browser keeps the CDN.
 */
import threeAddons from './three-addons.json';

const KIT = 'deepsteam://app/figure-kit/';
const KATEX =
  /^https:\/\/cdn\.jsdelivr\.net\/npm\/katex@0\.[\d.]+\/dist\/(?:contrib\/)?((?:katex|mhchem|auto-render)\.min\.(?:js|css))$/;
// The interface of three.js changes with every minor version.
const THREE =
  /^https:\/\/(?:unpkg\.com|cdn\.jsdelivr\.net\/npm)\/three@0\.160(?:\.\d+)?\/(?:build\/three\.module(?:\.min)?\.js|examples\/jsm\/(.+))$/;

/** The app's copy of a CDN file. Null outside the desktop app, or when it ships none. */
export function appCopyOf(address: string): string | null {
  if (globalThis.location?.protocol !== 'deepsteam:') return null;
  const formulas = address.match(KATEX);
  if (formulas) return KIT + formulas[1];
  const model = address.match(THREE);
  if (!model) return null;
  if (!model[1]) return `${KIT}three/three.module.min.js`;
  return threeAddons.includes(model[1]) ? `${KIT}three/addons/${model[1]}` : null;
}

/**
 * Point a page at the app's copies.
 *
 * An import map names the add-ons of three.js as one folder. Those that the app
 * ships get an entry of their own, which wins over the folder. The others still
 * come from the CDN, and find the same three.js.
 */
export function withAppCopies(html: string): string {
  return html
    .replace(/"([^"\n]+\/)"\s*:\s*"(https:\/\/[^"\n]+\/)"/g, (folder, key: string, url: string) =>
      [
        folder,
        ...threeAddons
          .filter((name) => html.includes(key + name) && appCopyOf(url + name))
          .map((name) => `"${key}${name}": "${url}${name}"`),
      ].join(', '),
    )
    .replace(/(["'])(https:\/\/[^"'\s]+)\1/g, (quoted, quote: string, url: string) => {
      const copy = appCopyOf(url);
      return copy ? quote + copy + quote : quoted;
    });
}
