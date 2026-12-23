import assert from "node:assert/strict";
import test from "node:test";

import zh from "../locales/zh/app.json";
import {
  readsQuestionsAtMedium,
  reasoningEffortLabel,
  reasoningEffortOptions,
  reasoningEffortOptionsFromSupportedLevels,
  setModelReasoningEffort,
} from "../lib/reasoning-effort";

const values = (binding: string, model: string, current = ""): string[] =>
  reasoningEffortOptions(binding, model, current).map((option) => option.value);

test("Gemini 3 and 2.5 Pro do not list the invalid none effort", () => {
  assert.deepEqual(values("gemini", "gemini-3.6-flash"), [
    "",
    "minimal",
    "low",
    "medium",
    "high",
  ]);
  assert.equal(values("gemini", "gemini-2.5-pro").includes("none"), false);
});

test("a stored value this table excludes stays visible so it can be reset", () => {
  // The recovery path for a profile already sending a rejected value: it has
  // to be selectable to be switched back to Auto.
  assert.deepEqual(values("gemini", "gemini-3.6-flash", "none"), [
    "",
    "minimal",
    "low",
    "medium",
    "high",
    "none",
  ]);
});

test("provider aliases resolve to the canonical adapter", () => {
  assert.deepEqual(values("google", "gemini-2.5-flash"), [
    "",
    "none",
    "low",
    "medium",
    "high",
  ]);
  assert.deepEqual(values("azure", "gpt-5.2"), [
    "",
    "none",
    "low",
    "medium",
    "high",
    "xhigh",
  ]);
  assert.deepEqual(values("claude", "claude-opus-5-6"), [
    "",
    "low",
    "medium",
    "high",
    "xhigh",
    "max",
  ]);
});

test("each Claude model offers the levels it accepts", () => {
  // tests/test_claude_models.py checks the same table on the server.
  const all = ["low", "medium", "high", "xhigh", "max"];
  const table: Record<string, string[]> = {
    "claude-opus-5-6": all,
    "claude-sonnet-5-6": all,
    "claude-fable-5-2": all,
    "claude-sonnet-5-5": ["none", ...all],
    "claude-haiku-5-5": ["none", ...all],
    "anthropic/claude-opus-4.8": ["none", ...all],
    "claude-sonnet-4-6": ["none", "low", "medium", "high", "max"],
    "claude-haiku-4-5-20251001": ["none", "low", "medium", "high"],
    "claude-sonnet-4-20250514": ["none", "low", "medium", "high"],
    "claude-3-7-sonnet-latest": ["none", "low", "medium", "high"],
    "claude-3-5-sonnet-20241022": [],
    "claude-opus-6": all,
  };
  for (const [model, levels] of Object.entries(table)) {
    assert.deepEqual(
      values("anthropic", model),
      levels.length ? ["", ...levels] : [],
      model,
    );
  }
});

test("Gemini 2.5 Flash can explicitly disable reasoning", () => {
  assert.deepEqual(values("gemini", "gemini-2.5-flash"), [
    "",
    "none",
    "low",
    "medium",
    "high",
  ]);
});

test("known reasoning families get conservative provider-specific choices", () => {
  assert.deepEqual(values("openai", "gpt-5.2"), [
    "",
    "none",
    "low",
    "medium",
    "high",
    "xhigh",
  ]);
  assert.deepEqual(values("anthropic", "claude-sonnet-4-5"), [
    "",
    "none",
    "low",
    "medium",
    "high",
  ]);
  assert.deepEqual(values("dashscope", "qwen3-max"), ["", "minimal", "high"]);
});

test("each OpenAI model offers the levels OpenAI accepts for it", () => {
  // OpenAI's own answers of 2026-12-22; tests/test_openai_model_limits.py
  // checks the same table on the server.
  const all = ["none", "low", "medium", "high", "xhigh", "max"];
  const table: Record<string, string[]> = {
    "gpt-5": ["minimal", "low", "medium", "high"],
    "gpt-5.1": all.slice(0, 4),
    "gpt-5.4-mini": all.slice(0, 5),
    "gpt-5.5": all.slice(0, 5),
    "gpt-5.5-pro": ["medium", "high", "xhigh"],
    "gpt-5.6-luna": all,
    "gpt-5.6-sol": all,
    "gpt-6-luna": all,
    "gpt-6.1-terra": all,
    "gpt-6.1-sol": all.slice(1),
    "gpt-6.2-sol": all.slice(1),
    "chat-latest": ["medium"],
    "o3-mini": ["low", "medium", "high"],
    "gpt-4o": [],
  };
  for (const [model, levels] of Object.entries(table)) {
    assert.deepEqual(
      values("openai", model),
      levels.length ? ["", ...levels] : [],
      model,
    );
  }
});

test("DeepSeek's own service offers off and its three strengths", () => {
  // tests/test_deepseek_strengths.py checks the same table on the server.
  for (const model of ["deepseek-flash", "deepseek-v4-pro", "deepseek-v4.1-flash"]) {
    assert.deepEqual(values("deepseek", model), ["", "none", "low", "high", "max"], model);
  }
  assert.deepEqual(values("deepseek", "deepseek-reasoner"), ["", "minimal", "high"]);
  assert.deepEqual(values("siliconflow", "deepseek-ai/DeepSeek-V4.1-Flash"), []);
});

test("OpenAI-compatible gateways expose explicit effort levels", () => {
  assert.deepEqual(values("custom", "idrouter/qd/lite"), [
    "",
    "none",
    "low",
    "medium",
    "high",
  ]);
  assert.deepEqual(values("openai-compatible", "gateway/model"), [
    "",
    "none",
    "low",
    "medium",
    "high",
  ]);
  assert.deepEqual(values("custom", "gateway/model", "vendor-level"), [
    "",
    "none",
    "low",
    "medium",
    "high",
    "vendor-level",
  ]);
});

test("Anthropic-compatible aliases follow the Anthropic model rules", () => {
  assert.deepEqual(values("anthropic-compatible", "claude-sonnet-4-5"), [
    "",
    "none",
    "low",
    "medium",
    "high",
  ]);
  assert.deepEqual(
    values("anthropic_compatible", "claude-opus-4-6").includes("adaptive"),
    false,
  );
});

test("unknown models stay hidden unless they already carry an override", () => {
  assert.deepEqual(values("openai", "gpt-4o"), []);
  assert.deepEqual(values("unknown", "model", "vendor-level"), [
    "",
    "vendor-level",
  ]);
});

test("managed profiles use only the provider-supported reasoning levels", () => {
  assert.deepEqual(
    reasoningEffortOptionsFromSupportedLevels(["medium", "high"]).map(
      (option) => option.value,
    ),
    ["", "medium", "high"],
  );
  assert.deepEqual(
    reasoningEffortOptionsFromSupportedLevels([
      "high",
      "",
      "high",
      "medium",
    ]).map((option) => option.value),
    ["", "high", "medium"],
  );
  assert.deepEqual(
    reasoningEffortOptionsFromSupportedLevels(["none", "low", "none"]).map(
      (option) => option.value,
    ),
    ["", "none", "low"],
  );
});

test("Auto removes the catalog field instead of persisting an empty string", () => {
  const model: { reasoning_effort?: string } = {
    reasoning_effort: "high",
  };
  setModelReasoningEffort(model, "");
  assert.equal("reasoning_effort" in model, false);

  setModelReasoningEffort(model, " medium ");
  assert.equal(model.reasoning_effort, "medium");
});


test("GLM effort choices follow the documented model family and retain invalid values for recovery", () => {
  assert.deepEqual(values("openai", "glm-5.3"), ["", "low", "high", "max"]);
  assert.deepEqual(values("zhipu", "glm-5.3"), ["", "low", "high", "max"]);
  assert.deepEqual(values("custom", "z-ai/glm-5.3"), ["", "low", "high", "max"]);
  assert.deepEqual(values("azure", "GLM-5.3"), ["", "low", "high", "max"]);
  assert.deepEqual(values("openai", "glm-4.7"), []);
  assert.deepEqual(values("openai", "glm-5.3-unknown"), []);
  assert.deepEqual(values("openai", "glm-5.3", "medium"), ["", "low", "high", "max", "medium"]);
  assert.deepEqual(values("openai", "glm-4.7", "vendor-level"), ["", "vendor-level"]);
});

test("every level a model page offers has a Chinese name", () => {
  for (const level of ["none", "minimal", "low", "medium", "high", "xhigh", "max"])
    assert.match((zh as Record<string, string>)[reasoningEffortLabel(level)] ?? "", /[\u4e00-\u9fff]/, level);
  assert.equal(reasoningEffortLabel("ultra"), "ultra");
});

test("the settings say when a question is read at a higher strength than chosen", () => {
  for (const model of ["gpt-6-luna", "gpt-6.2-sol", "openai/gpt-6.1-terra"]) {
    assert.equal(readsQuestionsAtMedium("openai", model, "low"), true);
  }
  assert.equal(readsQuestionsAtMedium("azure", "gpt-6-luna", "low"), true);
  assert.equal(readsQuestionsAtMedium("openai_codex", "gpt-6.1-sol", "low"), true);
  // Every other choice is sent as it is, and so is "low" to the other models.
  for (const effort of ["", undefined, "none", "medium", "high"]) {
    assert.equal(readsQuestionsAtMedium("openai", "gpt-6-luna", effort), false);
  }
  assert.equal(readsQuestionsAtMedium("openai", "gpt-5.4", "low"), false);
  assert.equal(readsQuestionsAtMedium("deepseek", "deepseek-flash", "low"), false);
});
