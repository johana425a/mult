import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";

const web = process.cwd();
const catalog = (language: string): Record<string, string> =>
  JSON.parse(fs.readFileSync(path.join(web, "locales", language, "app.json"), "utf8"));
const zh = catalog("zh");

test("a learning goal and its outline have one name each in the interface", () => {
  // What an outline was called before: a map, an atlas, a road of mastery.
  const old = /精通|掌握路径|学习地图|绘制|主题列表|主题大纲|关卡/;
  const left = Object.entries(zh).filter(([, text]) => old.test(text));
  assert.deepEqual(left, []);
  assert.equal(zh["Learning topics"], "学习目标");
  // The page inside must not carry the name of the way in.
  assert.notEqual(zh["Learning topics"], zh["Personalized Learning"]);
});

test("the tutor sends the learner to the page by the name it has on screen", () => {
  const mastery = path.join(web, "..", "deeptutor", "capabilities", "mastery");
  const english = catalog("en")["Learning topics"];
  for (const file of ["tools.py", "prompts/en/mastery_loop.yaml"]) {
    const text = fs.readFileSync(path.join(mastery, file), "utf8");
    assert.ok(text.includes(`${english} page (${zh["Learning topics"]} in the Chinese interface)`), file);
  }
  const prompt = fs.readFileSync(path.join(mastery, "prompts/zh/mastery_loop.yaml"), "utf8");
  assert.ok(prompt.includes(`从「${zh["Learning topics"]}」页面打开`));
});
