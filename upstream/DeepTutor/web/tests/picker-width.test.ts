import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";

/** Every file below components/ and features/ that opens a PickerShell. */
function pickers(folder: string): string[] {
  return fs.readdirSync(folder, { withFileTypes: true }).flatMap((entry) => {
    const place = path.join(folder, entry.name);
    if (entry.isDirectory()) return pickers(place);
    if (!entry.name.endsWith(".tsx")) return [];
    return fs.readFileSync(place, "utf8").includes("<PickerShell") ? [place] : [];
  });
}

test("the card of a picker has a width of its own", () => {
  const files = ["components", "features"].flatMap((folder) => pickers(path.join(process.cwd(), folder)));
  assert.ok(files.length >= 9, `found ${files.length} pickers`);
  for (const file of files) {
    const source = fs.readFileSync(file, "utf8");
    const card = /<PickerShell[\s\S]*?>\s*(?:\{\/\*[\s\S]*?\*\/\}\s*)?<div\s+className="([^"]*)"/.exec(source)?.[1];
    assert.ok(card, `${file}: no card below the shell`);
    // The dialog around it is as wide as its content: "all of it" means the longest line.
    assert.match(card, /(?:^|\s)w-\[min\(/, `${file}: ${card}`);
    assert.doesNotMatch(card, /(?:^|\s)w-full(?:\s|$)/, `${file}: ${card}`);
  }
});
