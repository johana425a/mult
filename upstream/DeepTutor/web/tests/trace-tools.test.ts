import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import path from "node:path";

import {
  cliArgvLabel,
  clipLabel,
  describeKnownTool,
  describeProviderTool,
  formatProgressLabel,
  mcpToolLabel,
  TOOL_VERBS,
} from "../lib/trace-tools";

/** Stands in for i18next: interpolates so assertions read like the UI does. */
const t = (key: string, opts?: Record<string, unknown>) =>
  key.replace(/\{\{(\w+)\}\}/g, (_m, name) => String(opts?.[name] ?? ""));

test("an MCP tool is named without its generated prefix", () => {
  assert.equal(
    mcpToolLabel("mcp_wolfram_WolframAlpha", "wolfram"),
    "WolframAlpha",
  );
});

test("a server whose own name contains an underscore is still stripped correctly", () => {
  // The reason the server id travels in metadata at all: splitting on
  // underscores here would name the tool "server_search" or "search" depending
  // on which split you guessed.
  assert.equal(
    mcpToolLabel("mcp_my_server_deep_search", "my_server"),
    "deep_search",
  );
});

test("a name that does not carry the expected prefix is left alone", () => {
  // Degrades to something true rather than slicing off a real part of the name.
  assert.equal(mcpToolLabel("search", "wolfram"), "search");
  assert.equal(mcpToolLabel("mcp_other_search", "wolfram"), "mcp_other_search");
});

test("a missing server id does not produce a bogus prefix", () => {
  assert.equal(mcpToolLabel("mcp_x_y", ""), "mcp_x_y");
});

test("CLI arguments join for display and nothing re-splits them", () => {
  assert.equal(
    cliArgvLabel(["diagram", "render", "--out", "a.png"]),
    "diagram render --out a.png",
  );
});

test("an argument containing a space is shown as it is", () => {
  // This is a label, not a command to copy: quoting it would imply a shell that
  // is deliberately not involved.
  assert.equal(cliArgvLabel(["export", "my file.png"]), "export my file.png");
});

test("a non-array args value degrades instead of rendering [object Object]", () => {
  assert.equal(cliArgvLabel("scene list"), "scene list");
  assert.equal(cliArgvLabel(undefined), "");
  assert.equal(cliArgvLabel({ a: 1 }), "");
});

test("a short label is untouched", () => {
  assert.equal(clipLabel("fetching pages", 40), "fetching pages");
});

test("a long label is clipped on a word boundary when one is near the cut", () => {
  const clipped = clipLabel(
    "fetching page seventeen of two hundred and twelve",
    20,
  );
  assert.ok(clipped.endsWith("…"));
  assert.ok(!clipped.includes("seventee…"), `mid-word cut: ${clipped}`);
  assert.ok(clipped.length <= 21);
});

test("a long unbroken label is still cut rather than overflowing", () => {
  const clipped = clipLabel("a".repeat(80), 20);
  assert.equal(clipped, `${"a".repeat(20)}…`);
});

test("surrounding whitespace never survives into the row", () => {
  assert.equal(formatProgressLabel("  indexing  "), "indexing");
});

// ── the whole row decision ───────────────────────────────────────────────

test("an MCP call names the service, with its tool trailing", () => {
  const row = describeProviderTool(
    "mcp_wolfram_WolframAlpha",
    { input: "2+2" },
    { source: "mcp", id: "wolfram" },
    t,
  );

  assert.deepEqual(row, {
    glyph: "link",
    verb: "Using wolfram",
    chip: "WolframAlpha",
    mono: true,
  });
});

test("a CLI call names the app, with its arguments trailing", () => {
  const row = describeProviderTool(
    "cli_blender",
    { args: ["render", "--out", "scene.png"] },
    { source: "cli", id: "blender" },
    t,
  );

  assert.deepEqual(row, {
    glyph: "command",
    verb: "Running blender",
    chip: "render --out scene.png",
    mono: true,
  });
});

test("a CLI call with no arguments still reads as a row", () => {
  const row = describeProviderTool(
    "cli_blender",
    {},
    { source: "cli", id: "blender" },
    t,
  );
  assert.equal(row?.verb, "Running blender");
  assert.equal(row?.chip, null);
});

test("a long argument list is clipped rather than pushing the row wide", () => {
  const row = describeProviderTool(
    "cli_blender",
    { args: ["render", "--input", "a".repeat(80)] },
    { source: "cli", id: "blender" },
    t,
  );
  assert.ok((row?.chip ?? "").length <= 49, row?.chip ?? "(no chip)");
});

test("a built-in tool is not a provider row", () => {
  // Returning something here would take over the hand-written descriptor for
  // every built-in and label them all generically.
  assert.equal(
    describeProviderTool("read_file", { path: "a.txt" }, null, t),
    null,
  );
  assert.equal(
    describeProviderTool("read_file", {}, { source: "", id: "" }, t),
    null,
  );
});

test("a provider kind this build does not know falls through to the generic row", () => {
  // Honest generic beats a confident wrong label.
  assert.equal(
    describeProviderTool(
      "xyz_thing",
      {},
      { source: "future-provider", id: "thing" },
      t,
    ),
    null,
  );
});

test("a provider with no id still names something rather than nothing", () => {
  const row = describeProviderTool("mcp_x_y", {}, { source: "mcp", id: "" }, t);
  assert.equal(row?.verb, "Using mcp_x_y");
});

/** The tools the Host gives the model itself. They are defined in its pinned
 *  runtime, not in this repository. */
const HOST_TOOLS = [
  "ask_user_question", "edit", "exit_plan_mode", "glob", "grep", "job_kill",
  "job_list", "job_output", "present", "pwsh", "read", "read_image",
  "todo_write", "write",
];

function sources(dir: string, suffix: string): string[] {
  return readdirSync(dir, { recursive: true, encoding: "utf8" })
    .filter((name) => name.endsWith(suffix) && !/node_modules|test/.test(name))
    .map((name) => readFileSync(path.join(dir, name), "utf8"));
}

test("every tool the app offers has a step name in the reader's words", () => {
  const web = process.cwd();
  const names = new Set(HOST_TOOLS);
  for (const text of sources(path.join(web, "..", "deeptutor"), ".py"))
    for (const match of text.matchAll(/ToolDefinition\(\s*name\s*=\s*["'](\w+)["']/g))
      names.add(match[1]);
  for (const text of sources(path.join(web, "..", "..", "..", "integration", "harness"), ".mjs")) {
    for (const match of text.matchAll(/name:\s*'([a-z]+(?:_[a-z]+)+)',\s*(?:label|description)/g))
      names.add(match[1]);
    const list = text.match(/WORKSPACE_TOOLS = \[([^\]]+)\]/)?.[1] ?? "";
    for (const match of list.matchAll(/'(\w+)'/g)) names.add(match[1]);
    const windows = text.match(/const whole = new Set\(\[([^\]]+)\]/)?.[1] ?? "";
    for (const match of windows.matchAll(/'(\w+)'/g)) names.add("cua_driver_native__" + match[1]);
  }
  names.delete("my_tool"); // the example in a docstring
  assert.ok(names.size > 100, `only ${names.size} tools were found`);
  assert.ok(names.has("mastery_quiz") && names.has("read_document") && names.has("surface_tools"));
  assert.ok(names.has("cua_driver_native__click"));

  const presentation = readFileSync(
    path.join(web, "features/chat/trace/TracePresentation.tsx"),
    "utf8",
  );
  const unnamed = [...names].filter(
    (name) => !describeKnownTool(name, {}, t) && !presentation.includes(`case "${name}":`),
  );
  assert.deepEqual(unnamed, []);

  for (const locale of ["en", "zh"]) {
    const texts = JSON.parse(readFileSync(path.join(web, `locales/${locale}/app.json`), "utf8"));
    assert.deepEqual(Object.values(TOOL_VERBS).filter((verb) => !texts[verb]), []);
  }
});

test("a known tool names what it worked on", () => {
  assert.deepEqual(describeKnownTool("read", { file_path: "D:\\课程\\绪论.md" }, t), {
    verb: "Reading file",
    chip: "绪论.md",
    mono: true,
  });
  assert.equal(describeKnownTool("grep", { path: "notes", pattern: "ATP" }, t)?.chip, "ATP");
  assert.equal(describeKnownTool("obsidian_read", {}, t)?.verb, "Using Obsidian");
  assert.equal(describeKnownTool("mastery_quiz", { question: "?" }, t)?.chip, null);
  assert.deepEqual(describeKnownTool("calculate", { steps: ["m = 0.31", " Km = m / 0.0096 "] }, t), {
    verb: "Calculating",
    chip: "Km = m / 0.0096",
    mono: true,
  });
  assert.equal(describeKnownTool("calculate", { steps: [] }, t)?.chip, null);
  const typed = describeKnownTool("cua_driver_native__type_text", { pid: 1, text: "渗透压" }, t);
  assert.deepEqual(typed, { verb: "Typing into a window", chip: "渗透压", mono: false });
  assert.equal(describeKnownTool("cua_driver_native__hotkey", { keys: ["ctrl", "s"] }, t)?.chip, "ctrl+s");
  assert.equal(describeKnownTool("cua_driver_native__click", { element_token: "s0000000a:4" }, t)?.chip, null);
  assert.deepEqual(describeKnownTool("mcp__playwright-mcp__browser_navigate", { url: "https://a.org" }, t), {
    verb: "Using the browser",
    chip: "https://a.org",
    mono: false,
  });
  assert.equal(describeKnownTool("something_new", {}, t), null);
  assert.equal(describeKnownTool("constructor", {}, t), null);
});
