import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import path from "node:path";

const source = readFileSync(
  path.resolve(process.cwd(), "lib/book-api.ts"),
  "utf8",
);

test("long-running Book operations use the streaming WebSocket transport", () => {
  // These operations routinely outlive the Next.js HTTP proxy's idle window.
  // Keeping this contract explicit prevents a future refactor from restoring
  // the false-failure pattern where REST disconnects while the backend keeps
  // generating the spine or page.
  assert.doesNotMatch(source, /\/books\/confirm-proposal/);
  assert.doesNotMatch(source, /\/books\/compile-page/);

  assert.match(source, /type:\s*["']confirm_proposal["']/);
  assert.match(source, /["']confirm_proposal_result["']/);
  assert.match(source, /type:\s*["']compile_page["']/);
  assert.match(source, /["']compile_page_result["']/);
});

test("every book address the page asks for exists on the server", () => {
  // The estimate was asked for outside /books and answered 404 every time;
  // the page hides that failure on purpose, so nobody saw it.
  const router = readFileSync(
    path.resolve(process.cwd(), "../deeptutor/api/routers/book.py"),
    "utf8",
  );
  const shape = (address: string) =>
    address.replace(/\$\{[^}]*\}|\{[^}]*\}/g, "*").replace(/\?.*$/, "");
  const known = new Set(
    [...router.matchAll(/@router\.\w+\(\s*"([^"]+)"/g)].map((match) => shape(match[1])),
  );
  const asked = [...source.matchAll(/[`"](\/[a-z-]+[^`"\s]*)[`"]/g)]
    .map((match) => match[1])
    .filter((address) => !address.startsWith("/ws") && !address.startsWith("/api"))
    .map(shape);
  assert.ok(asked.length > 10);
  assert.deepEqual(asked.filter((address) => !known.has(address)), []);
});
