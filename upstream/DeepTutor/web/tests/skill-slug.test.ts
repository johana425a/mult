import test from "node:test";
import assert from "node:assert/strict";

import {
  isValidSkillName,
  slugifySkillName,
} from "../lib/skill-slug";

test("slugifySkillName normalizes common free-text names", () => {
  assert.equal(
    slugifySkillName("Socratic Math Mentor"),
    "socratic-math-mentor",
  );
  assert.equal(slugifySkillName("My  Skill__v2"), "my-skill-v2");
  assert.equal(slugifySkillName("___Tutor!! 2026"), "tutor-2026");
});

test("slugifySkillName preserves valid hyphenated names", () => {
  assert.equal(slugifySkillName("proof-checker"), "proof-checker");
  assert.equal(slugifySkillName("math-v2"), "math-v2");
});

test("isValidSkillName mirrors backend skill name contract", () => {
  assert.equal(isValidSkillName("socratic-math-mentor"), true);
  assert.equal(isValidSkillName("a".repeat(64)), true);
  assert.equal(isValidSkillName(""), false);
  assert.equal(isValidSkillName("-teacher"), false);
  assert.equal(isValidSkillName("Teacher"), false);
  assert.equal(isValidSkillName("math_tutor"), false);
  assert.equal(isValidSkillName("a".repeat(65)), false);
});

test("a name is kept in the language it was typed in", () => {
  assert.equal(slugifySkillName("生化 教授"), "生化-教授");
  assert.equal(slugifySkillName("耐心的老师！"), "耐心的老师");
  assert.equal(slugifySkillName("ＡＢＣ老师"), "abc老师");
  assert.equal(slugifySkillName("한국어 선생님"), "한국어-선생님");
  for (const name of ["生化-教授", "耐心的老师", "せんせい", "учитель", "教".repeat(64)])
    assert.equal(isValidSkillName(name), true, name);
  for (const name of ["教".repeat(65), "-教授", "教授/上课", "教授。", "con", "lpt1"])
    assert.equal(isValidSkillName(name), false, name);
});
