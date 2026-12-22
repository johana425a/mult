import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import ts from "typescript";

/**
 * Which code a page brings along before anything is clicked (ADR 0023).
 *
 * `npm run perf:check` measures the bytes, and needs a production build. This
 * reads the same thing from the source: whatever a page reaches through plain
 * imports arrives with it, whatever sits behind `import()` arrives when used.
 */
const root = process.cwd();
const extensions = ["", ".ts", ".tsx", ".js", ".mjs", ".cjs", ".json", "/index.ts", "/index.tsx"];

function resolve(from: string, specifier: string): string | null {
  const base = specifier.startsWith("@/")
    ? path.join(root, specifier.slice(2))
    : specifier.startsWith(".")
      ? path.resolve(path.dirname(from), specifier)
      : null;
  if (!base) return `package:${specifier}`;
  for (const extension of extensions) {
    const file = base + extension;
    if (fs.existsSync(file) && fs.statSync(file).isFile()) return file;
  }
  return null;
}

/** Type-only imports leave no code behind. */
function bringsCode(statement: ts.Statement): string | null {
  if (ts.isImportDeclaration(statement)) {
    const clause = statement.importClause;
    const named = clause?.namedBindings;
    const typesOnly =
      clause?.isTypeOnly ||
      (clause &&
        !clause.name &&
        named &&
        ts.isNamedImports(named) &&
        named.elements.length > 0 &&
        named.elements.every((element) => element.isTypeOnly));
    return typesOnly ? null : (statement.moduleSpecifier as ts.StringLiteral).text;
  }
  if (ts.isExportDeclaration(statement) && statement.moduleSpecifier && !statement.isTypeOnly) {
    return (statement.moduleSpecifier as ts.StringLiteral).text;
  }
  return null;
}

const known = new Map<string, string[]>();
function importsOf(file: string): string[] {
  const seen = known.get(file);
  if (seen) return seen;
  const found: string[] = [];
  known.set(file, found);
  if (file.startsWith("package:") || file.endsWith(".json")) return found;
  const source = ts.createSourceFile(file, fs.readFileSync(file, "utf8"), ts.ScriptTarget.Latest);
  for (const statement of source.statements) {
    const specifier = bringsCode(statement);
    const target = specifier && resolve(file, specifier);
    if (target) found.push(target);
  }
  return found;
}

const shown = (file: string) =>
  file.startsWith("package:") ? file : path.relative(root, file).replaceAll("\\", "/");

/** Every module a page loads at once, each with the way there. */
function loadedWith(page: string): Map<string, string> {
  const start = path.join(root, page);
  const way = new Map([[start, shown(start)]]);
  const queue = [start];
  while (queue.length) {
    const file = queue.shift()!;
    for (const next of importsOf(file)) {
      if (way.has(next)) continue;
      way.set(next, `${way.get(file)}\n  -> ${shown(next)}`);
      queue.push(next);
    }
  }
  return new Map([...way].map(([file, route]) => [shown(file), route]));
}

const conversations = [
  "app/(workspace)/chat/page.tsx",
  "app/(workspace)/chat/[sessionId]/page.tsx",
  "app/(workspace)/learning/mastery/[pathId]/sessions/[sessionId]/page.tsx",
  "app/(workspace)/learning/reading/[workspaceId]/sessions/[sessionId]/page.tsx",
];

/** Large parts that a conversation needs later, or not at all. */
const notWithAConversation = {
  "package:mdast-util-from-markdown": "the Markdown parser",
  "package:tailwind-merge": "the dialogs' class merging",
  "features/settings/store/SettingsStore.tsx": "the settings page",
  "features/knowledge/api/client.ts": "connecting, indexing and uploading knowledge bases",
  "lib/desktop-controls/background-jobs.js": "the job monitor",
  "components/common/SimpleMarkdownRenderer.tsx": "the plain Markdown renderer",
  "components/common/RichMarkdownRenderer.tsx": "the rich Markdown renderer",
  "components/quiz/QuizViewer.tsx": "the quiz",
};

for (const page of conversations) {
  test(`${page} starts without the parts that are used later`, () => {
    const loaded = loadedWith(page);
    assert.ok(loaded.has("components/chat/home/ChatComposer.tsx"), "the message box is on the page");
    for (const [part, name] of Object.entries(notWithAConversation)) {
      assert.equal(loaded.get(part), undefined, `${name} is loaded with the page:\n${loaded.get(part)}`);
    }
  });
}

test("the writing page starts without its sample text", () => {
  const loaded = loadedWith("app/(workspace)/co-writer/page.tsx");
  assert.equal(loaded.get("app/(workspace)/co-writer/sampleTemplate.ts"), undefined);
});
