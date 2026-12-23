import assert from "node:assert/strict";
import test from "node:test";

import { containersOf } from "../lib/markdown-container";

const leadOfLast = (text: string) => containersOf(text)(text.lastIndexOf("\\[")).lead;

test("a further line of a block begins like the lines around it", () => {
  const written: [text: string, lead: string][] = [
    ["plain \\[", ""],
    ["> \\[", "> "],
    ["1. a\n   \\[", "   "],
    ["1. 速率：\\[", "   "],
    ["1.  a\n    \\[", "    "],
    ["10. a\n    \\[", "    "],
    ["-\ta\n\t\\[", "    "],
    ["- 1. x\n     \\[", "     "],
    ["- 1. x\n  \\[", "  "],
    ["- a\n  - b\n    \\[", "    "],
    ["- a\n  - b\n  \\[", "  "],
    ["* a\n\n  b\n* c\n\n  d \\[", "  "],
    ["1. a\n\n   b\n\n   \\[", "   "],
  ];
  for (const [text, lead] of written) assert.equal(leadOfLast(text), lead, JSON.stringify(text));
});

test("a list item is over where the text stands left of it or a new block begins", () => {
  const written: [text: string, lead: string][] = [
    ["    \\[", ""],
    ["10. a\n   \\[", ""],
    ["1. a\n\n第一段\n   \\[", ""],
    ["1. a\n第一段\n   \\[", "   "],
    ["10. a\n## H\n    \\[", ""],
    ["10. a\n$$\nx\n$$\n    \\[", ""],
    ["1. a\n  - b\n   \\[", ""],
  ];
  for (const [text, lead] of written) assert.equal(leadOfLast(text), lead, JSON.stringify(text));
});

test("quotes and lists stand in one another", () => {
  const written: [text: string, lead: string][] = [
    ["> 1. a\n>    \\[", ">    "],
    ["> 1. a\n\n>    \\[", "> "],
    ["> a\n\n1. b\n   \\[", "   "],
    ["1. a\n   > b\n   > \\[", "   > "],
    ["1. a\n   > - q\n   >   \\[", "   >   "],
    ["1. a\n   > q\n\n   \\[", "   "],
    ["1. a\n\n> q\n\n   \\[", ""],
    ["- > \\[", "  > "],
    ["- > q\n\n  \\[", "  "],
  ];
  for (const [text, lead] of written) assert.equal(leadOfLast(text), lead, JSON.stringify(text));
});

test("a place knows the text before it, and the text of a quote loses its marks", () => {
  const text = "- b\n  甲 \\[z\\]\n\n> > q\n> > \\[y\\]\n\n文\n\n    \\[x\\]";
  const at = containersOf(text);
  assert.equal(at(text.indexOf("\\[z")).before, "甲 ");
  const quoted = at(text.indexOf("\\[y"));
  assert.equal(quoted.inside("a\n> > b\n>> c\n> > > d"), "a\nb\nc\n> d");
  assert.equal(quoted.isCode, false);
  assert.equal(at(text.indexOf("\\[x")).isCode, true);
  // A place further up may be asked for again.
  assert.equal(at(text.indexOf("\\[z")).lead, "  ");
});

test("a long text is read once, not once for every place", () => {
  const text = "   \\[x\\]\n".repeat(20_000);
  const at = containersOf(text);
  const start = performance.now();
  for (const match of text.matchAll(/\\\[/g)) at(match.index);
  assert.ok(performance.now() - start < 2_000);
});
