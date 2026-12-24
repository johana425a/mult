import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import {
  DEFAULT_FONT_SIZE,
  DEFAULT_LINE_WIDTH,
  DEFAULT_READER_DISPLAY_PREFERENCES,
  MAX_FONT_SIZE,
  MAX_LINE_WIDTH,
  MIN_FONT_SIZE,
  MIN_LINE_WIDTH,
  normaliseReaderDisplayPreferences,
  readerDisplayShortcut,
  readerPaper,
} from "../lib/reading-display-preferences";

const reader = readFileSync("components/reading/TextUnitView.tsx", "utf8");
const controls = readFileSync("components/reading/ReaderDisplayControls.tsx", "utf8");
const preferenceStore = readFileSync("lib/reading-display-preferences.ts", "utf8");
const en = readFileSync("locales/en/app.json", "utf8");
const zh = readFileSync("locales/zh/app.json", "utf8");

test("text reader exposes persistent display preferences", () => {
  assert.match(preferenceStore, /dt\.reader\.textPreferences/);
  assert.deepEqual(
    [DEFAULT_FONT_SIZE, MIN_FONT_SIZE, MAX_FONT_SIZE],
    [17, 12, 28],
  );
  assert.deepEqual(
    [DEFAULT_LINE_WIDTH, MIN_LINE_WIDTH, MAX_LINE_WIDTH],
    [84, 48, 104],
  );
  assert.match(preferenceStore, /browserStorage\.writeRaw\(\s*"local"/);
  assert.match(reader, /saveReaderDisplayPreferences\(merged\)/);
});

test("reset includes typography and theme preferences", () => {
  assert.deepEqual(DEFAULT_READER_DISPLAY_PREFERENCES, {
    fontSize: 17,
    lineWidth: 84,
    serif: true,
    readerTheme: "auto",
    spreadMode: "none",
  });
  assert.match(
    reader,
    /updatePreferences\(DEFAULT_READER_DISPLAY_PREFERENCES\)/,
  );
});

test("stored preferences are bounded and malformed values fall back", () => {
  assert.deepEqual(
    normaliseReaderDisplayPreferences({
      fontSize: 100,
      lineWidth: 3,
      serif: false,
      readerTheme: "night",
      spreadMode: "auto",
    }),
    {
      fontSize: 28,
      lineWidth: 48,
      serif: false,
      readerTheme: "night",
      spreadMode: "auto",
    },
  );
  assert.deepEqual(
    normaliseReaderDisplayPreferences({ readerTheme: "invalid" }),
    {
      fontSize: 17,
      lineWidth: 84,
      serif: true,
      readerTheme: "auto",
      spreadMode: "none",
    },
  );
});

function brightness(colour: string): number {
  const [red, green, blue] = [1, 3, 5].map((at) => {
    const part = parseInt(colour.slice(at, at + 2), 16) / 255;
    return part <= 0.04045 ? part / 12.92 : ((part + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * red + 0.7152 * green + 0.0722 * blue;
}

test("everything on a paper of its own can be read, whatever theme the app has", () => {
  assert.equal(readerPaper("auto"), null);
  for (const theme of ["sepia", "night"] as const) {
    const paper = readerPaper(theme)! as unknown as Record<string, string>;
    for (const ink of ["color", "accent", "--foreground", "--muted-foreground", "--primary", "--destructive"]) {
      for (const ground of ["background", "--card", "--muted"]) {
        const [light, dark] = [brightness(paper[ink]), brightness(paper[ground])].sort((a, b) => b - a);
        const contrast = (light + 0.05) / (dark + 0.05);
        assert.ok(contrast >= 4.5, `${ink} on ${ground} of ${theme}: ${contrast.toFixed(1)}`);
      }
    }
  }
});

test("keyboard zoom is handled only while the reader is active", () => {
  const input = {
    key: "+",
    modifier: true,
    readerHovered: false,
    readerFocused: false,
  };
  assert.equal(readerDisplayShortcut(input), null);
  assert.equal(
    readerDisplayShortcut({ ...input, readerHovered: true }),
    "increase",
  );
  assert.equal(
    readerDisplayShortcut({ ...input, key: "-", readerFocused: true }),
    "decrease",
  );
  assert.equal(
    readerDisplayShortcut({ ...input, key: "0", readerHovered: true }),
    "reset",
  );
  assert.equal(
    readerDisplayShortcut({ ...input, modifier: false, readerHovered: true }),
    null,
  );
  assert.match(reader, /root\?\.matches\(":hover"\)/);
  assert.match(reader, /root\.contains\(document\.activeElement\)/);
  assert.match(reader, /event\.preventDefault\(\)/);
});

test("reader display copy is translated", () => {
  for (const key of [
    "Smaller text ({{percent}}%)",
    "Larger text ({{percent}}%)",
    "Reset reading display",
    "Use sans-serif font",
    "Use serif font",
    "Change line width ({{width}} characters)",
    "Change reading theme",
    "Switch to two-page spread",
    "Switch to single-page view",
  ]) {
    const escaped = key.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    assert.match(en, new RegExp(`"${escaped}": "`));
    assert.match(zh, new RegExp(`"${escaped}": "[^"]+"`));
  }
});

test("the reader's state is spoken by the control that changes it", () => {
  const view = controls;

  // The size and width used to sit in silent spans beside their buttons —
  // visible to a sighted reader, announced to nobody, and reading like debug
  // output. Carrying them in the label means pressing a control says what it
  // did, so the readouts had somewhere to go.
  assert.match(view, /Smaller text \(\{\{percent\}\}%\)/);
  assert.match(view, /Change line width \(\{\{width\}\} characters\)/);
  assert.doesNotMatch(view, /font-mono/);

  // And both translations have to keep the interpolation, or the label reads
  // out the literal placeholder.
  for (const bundle of [en, zh]) {
    assert.match(bundle, /"Smaller text \(\{\{percent\}\}%\)": "[^"]*\{\{percent\}\}/);
    assert.match(
      bundle,
      /"Change line width \(\{\{width\}\} characters\)": "[^"]*\{\{width\}\}/,
    );
  }
});

test("the reader states its position once", () => {
  const pane = readFileSync("components/reading/ReaderPane.tsx", "utf8");
  const view = reader;

  // The header owns it, because it is the only line present in every render
  // mode — a scrolled PDF has no pager to read it off. The paged text view
  // therefore keeps the arrows and drops the sentence, which used to repeat
  // the header's own count 44px underneath it in different words.
  assert.match(pane, /\{\{place\}\} \/ \{\{total\}\}/);
  assert.doesNotMatch(view, /of \{\{total\}\}/);
  assert.match(view, /Previous \{\{unit\}\}/);
  assert.match(view, /Next \{\{unit\}\}/);
});

test("every part of a web page is measured from the size chosen in the reader", () => {
  const css = readFileSync("app/globals.css", "utf8");
  const rules = [...css.matchAll(/^([.[][^{}]*)\{([^{}]*)\}/gm)].map(([, selector, body]) => ({
    selector: selector.trim(),
    body,
  }));
  const fixed = rules
    .filter(({ selector, body }) =>
      /^\.(prose|md-renderer) /.test(selector) && /text-(xs|sm|base|lg|\dxl|xl)\b|size: [\d.]+rem/.test(body))
    // The reader's pages give inline code a class of its own.
    .map(({ selector }) => selector.split(" ")[1])
    .filter((part) => !part.startsWith("code:"));
  assert.ok(fixed.includes("h1") && fixed.includes(".md-code-block__code"));
  const measured = rules
    .filter(({ selector, body }) =>
      selector.startsWith("[data-reader-unit] .md-renderer.prose ") && /size: [\d.]+em/.test(body))
    .flatMap(({ selector }) => selector.split(".prose ")[1].match(/[.\w][\w-]*/g) ?? []);
  assert.deepEqual(fixed.filter((part) => !measured.includes(part)), []);
});
