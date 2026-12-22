import { expect, it } from "vitest";
import { draftFromUnsent } from "@/features/chat/model/unsent-draft";

it("gives a message that is not sent back to an empty box", () => {
  expect(draftFromUnsent({ role: "user", content: "很长的问题" }, "")).toBe("很长的问题");
  expect(draftFromUnsent({ role: "user", content: "很长的问题" }, " \n")).toBe("很长的问题");
});

it("never replaces what was typed in the meantime", () => {
  expect(draftFromUnsent({ role: "user", content: "很长的问题" }, "新的问题")).toBe("");
  expect(draftFromUnsent({ role: "assistant", content: "回答" }, "")).toBe("");
  expect(draftFromUnsent(undefined, undefined)).toBe("");
});
