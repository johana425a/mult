import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { execFileSync } from "node:child_process";
import test from "node:test";
import ts from "typescript";

const root = process.cwd();
const portablePath = (value: string) => value.replaceAll("\\", "/");
const sourceRoots = [
  "app",
  "components",
  "context",
  "features",
  "hooks",
  "lib",
  "shared",
];

function sourceFiles(relativeRoot: string): string[] {
  const start = path.join(root, relativeRoot);
  const result: string[] = [];
  const visit = (directory: string) => {
    for (const entry of fs.readdirSync(directory, { withFileTypes: true })) {
      const target = path.join(directory, entry.name);
      if (entry.isDirectory()) visit(target);
      else if (/\.(?:ts|tsx)$/.test(entry.name)) result.push(target);
    }
  };
  visit(start);
  return result;
}

const allSources = sourceRoots.flatMap(sourceFiles);

test("browser storage methods stay behind the shared boundary", () => {
  const violations = allSources
    .filter((file) => !portablePath(file).endsWith("components/ThemeScript.tsx"))
    .filter((file) => !portablePath(file).includes("shared/storage/"))
    .filter((file) =>
      /(?:window\.)?(?:localStorage|sessionStorage)\.(?:getItem|setItem|removeItem)/.test(
        fs.readFileSync(file, "utf8"),
      ),
    )
    .map((file) => portablePath(path.relative(root, file)));
  assert.deepEqual(violations, []);
});

test("raw fetch is limited to the shared API client and media preview", () => {
  const allow = new Set([
    "shared/api/client.ts",
    "components/chat/preview/FilePreviewDrawer.tsx",
  ]);
  const violations = allSources
    .filter((file) => /\bfetch\(/.test(fs.readFileSync(file, "utf8")))
    .map((file) => portablePath(path.relative(root, file)))
    .filter((file) => !allow.has(file));
  assert.deepEqual(violations, []);
});

test("questions are asked in a window of the app, not of the system (ADR 0067)", () => {
  const violations = allSources
    .filter((file) => /\bwindow\.(?:confirm|alert|prompt)\(/.test(fs.readFileSync(file, "utf8")))
    .map((file) => portablePath(path.relative(root, file)))
    .filter((file) => file !== "lib/ask-confirm.ts");
  assert.deepEqual(violations, []);
});

test("source modules cannot import Next route pages", () => {
  const violations = allSources
    .filter((file) =>
      /from\s+["'][^"']*\/page["']/.test(fs.readFileSync(file, "utf8")),
    )
    .map((file) => portablePath(path.relative(root, file)));
  assert.deepEqual(violations, []);
});

test("the canonical tooltip owns every tooltip role and guards import paths", () => {
  const roleOwners = allSources
    .filter((file) => /role=["']tooltip["']/.test(fs.readFileSync(file, "utf8")))
    .map((file) => portablePath(path.relative(root, file)));
  assert.deepEqual(roleOwners.sort(), [
    "shared/ui/Tooltip.tsx",
    "shared/ui/TooltipLayer.tsx",
  ].sort());
  assert.equal(fs.existsSync(path.join(root, "components/common/Tooltip.tsx")), false);
  assert.equal(fs.existsSync(path.join(root, "components/ui/Tooltip.tsx")), false);

  const legacyImports = allSources
    .filter((file) =>
      /@\/components\/(?:common|ui)\/Tooltip/.test(
        fs.readFileSync(file, "utf8"),
      ),
    )
    .map((file) => portablePath(path.relative(root, file)));
  assert.deepEqual(legacyImports, []);

  const eslintConfig = fs.readFileSync(path.join(root, "eslint.config.mjs"), "utf8");
  assert.match(eslintConfig, /no-restricted-imports/);
  assert.match(eslintConfig, /JSXAttribute\[name\.name='title'\]/);
});

test("every lazily loaded component waits inside its own boundary", () => {
  // next/dynamic adds a boundary only when it is given `loading` or
  // `ssr: false`. Without one, the wait blanks the whole page.
  const violations: string[] = [];
  let checked = 0;
  for (const file of allSources) {
    const source = fs.readFileSync(file, "utf8");
    const importName = /import\s+(\w+)\s+from\s+["']next\/dynamic["']/.exec(source)?.[1];
    if (!importName) continue;
    const tree = ts.createSourceFile(file, source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
    const visit = (node: ts.Node) => {
      if (ts.isCallExpression(node) && node.expression.getText(tree) === importName) {
        checked += 1;
        const options = node.arguments[1];
        const bounded =
          options !== undefined &&
          ts.isObjectLiteralExpression(options) &&
          options.properties.some((property) => {
            const name = property.name?.getText(tree);
            if (name === "loading") return true;
            return (
              name === "ssr" &&
              ts.isPropertyAssignment(property) &&
              property.initializer.kind === ts.SyntaxKind.FalseKeyword
            );
          });
        if (!bounded) {
          const { line } = tree.getLineAndCharacterOfPosition(node.getStart(tree));
          violations.push(`${portablePath(path.relative(root, file))}:${line + 1}`);
        }
      }
      ts.forEachChild(node, visit);
    };
    visit(tree);
  }
  assert.ok(checked > 0);
  assert.deepEqual(violations, []);
});

test("tracked source contains no editor backups or generated trash", () => {
  const suspicious = execFileSync("git", ["ls-files", "web"], {
    cwd: path.dirname(root),
    encoding: "utf8",
  })
    .split("\n")
    .filter(Boolean)
    .filter(
      (file) =>
        /(?:~|\.bak|\.orig|\.rej)$/.test(file) || file.endsWith("/.DS_Store"),
    );
  assert.deepEqual(suspicious, []);
});
