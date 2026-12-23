import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import assert from "node:assert/strict";

import { THEME_CLASSES } from "../lib/theme";

const read = (file: string) =>
  fs.readFileSync(path.resolve(process.cwd(), file), "utf8");
const globals = read("app/globals.css");
const scenic = read("app/scenic-themes.css");

type Tokens = Record<string, string>;
type Rgb = [number, number, number];

function tokensOf(css: string, selector: string): Tokens {
  const start = css.indexOf(`${selector}{`) >= 0
    ? css.indexOf(`${selector}{`)
    : css.indexOf(`${selector} {`);
  assert.ok(start >= 0, `missing block ${selector}`);
  const body = css.slice(css.indexOf("{", start) + 1, css.indexOf("}", start));
  return Object.fromEntries(
    [...body.matchAll(/(--[\w-]+)\s*:\s*([^;]+)/g)].map((m) => [m[1], m[2].trim()]),
  );
}

function hex(value: string): Rgb {
  const m = /^#([0-9a-f]{6})$/i.exec(value);
  assert.ok(m, `not a plain colour: ${value}`);
  return [0, 2, 4].map((i) => parseInt(m[1].slice(i, i + 2), 16)) as Rgb;
}

const mix = (over: Rgb, under: Rgb, alpha: number) =>
  over.map((c, i) => c * alpha + under[i] * (1 - alpha)) as Rgb;

function luminance(rgb: Rgb): number {
  const [r, g, b] = rgb.map((c) => {
    const v = c / 255;
    return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

function contrast(a: Rgb, b: Rgb): number {
  const [x, y] = [luminance(a), luminance(b)].sort((p, q) => q - p);
  return (x + 0.05) / (y + 0.05);
}

function readable(name: string, text: Rgb, surface: Rgb, minimum = 4.5) {
  const ratio = contrast(text, surface);
  assert.ok(ratio >= minimum, `${name}: ${ratio.toFixed(2)} is below ${minimum}`);
}

const PAGE_THEMES = { "Moonlit River": ".theme-snow", "Sunrise River": ":root" };

test("text in the two scenic themes is readable on every surface", () => {
  for (const [name, selector] of Object.entries(PAGE_THEMES)) {
    const t = tokensOf(globals, `  ${selector}`);
    for (const surface of ["--background", "--card", "--popover", "--secondary", "--muted", "--accent"]) {
      readable(`${name} text on ${surface}`, hex(t["--foreground"]), hex(t[surface]), 7);
    }
    for (const surface of ["--background", "--card", "--popover", "--secondary", "--muted"]) {
      readable(`${name} secondary text on ${surface}`, hex(t["--muted-foreground"]), hex(t[surface]));
    }
    for (const tone of ["--primary", "--destructive"]) {
      readable(`${name} label on ${tone}`, hex(t[`${tone}-foreground`]), hex(t[tone]));
      readable(`${name} ${tone} as text`, hex(t[tone]), hex(t["--background"]));
    }
    readable(`${name} link on a tinted surface`, hex(t["--primary"]), hex(t["--muted"]));
    for (const tone of ["--success", "--warning", "--info"]) {
      readable(`${name} ${tone}`, hex(t[tone]), hex(t[`${tone}-surface`]));
      readable(`${name} ${tone}-foreground`, hex(t[`${tone}-foreground`]), hex(t[`${tone}-surface`]));
    }
  }
});

test("category tints are readable on their own wash", () => {
  for (const [name, page, block] of [
    ["Moonlit River", ".theme-snow", ":root.theme-snow{--ds-tint-sky"],
    ["Sunrise River", ":root", ":root:not(.dark):not(.theme-snow){--ds-tint-sky"],
  ] as const) {
    const start = scenic.indexOf(block);
    assert.ok(start >= 0, `${name} has no tints`);
    const tints = tokensOf(scenic.slice(start), block.split("{")[0]);
    const card = hex(tokensOf(globals, `  ${page}`)["--card"]);
    const alpha = parseFloat(tints["--ds-tint-mix"]) / 100;
    const colours = Object.entries(tints).filter(([key]) => key !== "--ds-tint-mix");
    assert.equal(colours.length, 10);
    for (const [key, value] of colours) {
      readable(`${name} ${key}`, hex(value), mix(hex(value), card, alpha));
    }
  }
});

test("the night sidebar keeps its own light text", () => {
  const frame = [...tokensOf(globals, "  .theme-snow")["--ds-frame"].matchAll(/#[0-9a-f]{6}/gi)]
    .map((m) => hex(m[0]));
  assert.ok(frame.length >= 2);
  const night = tokensOf(scenic, ":root.theme-snow [data-app-sidebar]");
  for (const stop of frame) {
    readable("night text", hex(night["--foreground"]), stop, 7);
    readable("night secondary text", hex(night["--muted-foreground"]), stop);
    readable("night accent", hex(night["--primary"]), stop);
  }
});

test("the pictures ship with the app and stay out of the dark themes", () => {
  const urls = [...globals.matchAll(/url\("(\/themes\/[^"]+)"\)/g)].map((m) => m[1]);
  assert.equal(urls.length, 4);
  for (const url of urls) {
    const svg = read(path.join("public", url));
    assert.match(svg, /^<svg /);
    assert.doesNotMatch(svg, /<script|<foreignObject|https?:\/\/(?!www\.w3\.org)/);
  }
  assert.equal(tokensOf(globals, "  .dark")["--ds-scene"], "none");
});

test("white labels are readable on every stop of the red gradients", () => {
  const stops = [...scenic.matchAll(/linear-gradient\(100deg,(#[0-9a-f]{6}),(#[0-9a-f]{6})\)/gi)]
    .flatMap((m) => [m[1], m[2]]);
  assert.ok(stops.length >= 6);
  for (const stop of new Set(stops)) readable(`white on ${stop}`, hex("#ffffff"), hex(stop));
});

test("a toast is opaque, so a picture never shows through its text", () => {
  const toast = read("components/common/ToastViewport.tsx").split("function toneClass")[1];
  assert.equal(toast.match(/var\(--popover\)/g)?.length, 3);
  assert.doesNotMatch(toast, /\]\/\d|-500\/\d/);
});

test("rules for one preview tile cannot match through the window's own theme class", () => {
  const rules = scenic.match(/^.*\.ds-theme-preview.*\{.*$/gm) ?? [];
  const themed = rules.filter((rule) => /\.(dark|theme-)/.test(rule));
  assert.ok(themed.length >= 5);
  for (const rule of themed) assert.match(rule, /^\.ds-theme-tile\.(dark|theme-\w+) /);
});

test("every theme gives card edges, glow and second colour a value of its own", () => {
  // Without a hairline value, card edges fall back to the text colour: hard
  // black or white outlines around every card.
  const amber = read("app/deepsteam-theme.css");
  const blocks: Record<string, Tokens> = {
    snow: tokensOf(globals, "  .theme-snow"),
    light: tokensOf(globals, "  :root"),
    dark: tokensOf(amber, '.dark[data-theme-preview="dark"]'),
    glass: tokensOf(globals, "  .theme-glass"),
  };
  assert.deepEqual(Object.keys(blocks).sort(), Object.keys(THEME_CLASSES).sort());
  for (const [theme, tokens] of Object.entries(blocks)) {
    for (const token of ["--ds-glow", "--ds-hair", "--ds-accent2"]) {
      assert.ok(tokens[token] && tokens[token] !== "initial", `${theme} has no ${token}`);
    }
  }
});

test("the Chinese font list does not depend on where next/font lands in the bundle", () => {
  assert.match(read("app/deepsteam-theme.css"), /html:root\{--font-sans:[^;]*"Microsoft YaHei/);
});

test("a preview tile wears the same classes as the window", () => {
  assert.deepEqual(THEME_CLASSES, {
    snow: ["theme-snow"],
    light: [],
    dark: ["dark"],
    glass: ["dark", "theme-glass"],
  });
  const card = read("components/settings/ThemePreviewCard.tsx");
  assert.doesNotMatch(card, /#[0-9a-f]{6}/i, "previews read tokens, never copies of them");
  assert.match(globals, /\.theme-light,\s*:root\s*\{/);
});
