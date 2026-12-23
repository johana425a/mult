export type ReasoningEffortOption = {
  value: string;
  label: string;
};

const LABELS: Record<string, string> = {
  "": "Provider default (Auto)",
  none: "None",
  minimal: "Minimal",
  low: "Low",
  medium: "Medium",
  high: "High",
  xhigh: "Extra high",
  max: "Maximum",
  adaptive: "Adaptive",
};

// Mirrors the reasoning-relevant half of PROVIDER_ALIASES in
// deeptutor/services/provider_registry.py. A profile stored as "azure" or
// "openai-compatible" resolves to the same adapter as its canonical name, so
// the lookup below has to see the canonical name or the selector vanishes.
const PROVIDER_ALIASES: Record<string, string> = {
  azure: "azure_openai",
  azureopenai: "azure_openai",
  google: "gemini",
  google_genai: "gemini",
  claude: "anthropic",
  openai_compatible: "custom",
  anthropic_compatible: "custom_anthropic",
};

const OPENAI_PROVIDERS = new Set([
  "openai",
  "azure_openai",
  "openai_codex",
  "github_copilot",
]);
const BINARY_THINKING_PROVIDERS = new Set([
  "deepseek",
  "volcengine",
  "volcengine_coding_plan",
  "byteplus",
  "byteplus_coding_plan",
  "dashscope",
  "minimax",
]);

function includesAny(value: string, patterns: string[]): boolean {
  return patterns.some((pattern) => value.includes(pattern));
}

function options(values: string[], current: string): ReasoningEffortOption[] {
  const normalizedCurrent = current.trim().toLowerCase();
  const resolved = [...values];
  if (normalizedCurrent && !resolved.includes(normalizedCurrent)) {
    resolved.push(normalizedCurrent);
  }
  if (resolved.length === 0) return [];
  return ["", ...resolved].map((value) => ({
    value,
    label: LABELS[value] ?? value,
  }));
}

/**
 * Return conservative reasoning-effort choices for a provider/model pair.
 *
 * The provider adapters do not share one universal enum. In particular,
 * Gemini 3 and Gemini 2.5 Pro reject `none`, while several OpenAI-compatible
 * providers only expose an on/off thinking switch. Unknown model families stay
 * hidden unless a catalog already contains an explicit value.
 *
 * A value already stored for the model is always listed even when this table
 * excludes it, so a hand-edited or newly-invalidated setting stays visible and
 * can be reset to Auto — that is the recovery path for a profile that is
 * currently sending a value its provider rejects.
 */
/** The name of a level as an English key for `t()`; an unknown one is shown as it is. */
export function reasoningEffortLabel(value: string): string {
  return Object.hasOwn(LABELS, value) ? LABELS[value] : value;
}

export function reasoningEffortOptions(
  binding: string | null | undefined,
  model: string | null | undefined,
  current = "",
  declaredReasoning?: boolean | null,
): ReasoningEffortOption[] {
  const fromTables = tableReasoningEffortOptions(binding, model, current);
  // A user who declared the model's reasoning support in Settings overrides
  // the tables: "yes" exposes the cross-gateway levels when the tables know
  // nothing, "no" hides the control (a stored value stays visible so it can
  // still be reset).
  if (declaredReasoning === true && fromTables.length === 0) {
    return options(["none", "low", "medium", "high"], current);
  }
  if (declaredReasoning === false) {
    return options([], current);
  }
  return fromTables;
}

/**
 * The strengths a Claude model takes, by the family and version in its name.
 * Keep it like claude_efforts() in deeptutor/services/llm/anthropic_models.py.
 */
function claudeEfforts(model: string): string[] {
  const name =
    /claude-(?:(opus|sonnet|haiku|fable|mythos)-)?(\d{1,2})(?:[-.](\d{1,2}))?(?!\d)(?:-(opus|sonnet|haiku))?/.exec(
      model,
    );
  const family = name?.[1] ?? name?.[4];
  if (!name || !family) return [];
  const version = Number(name[2]) * 100 + Number(name[3] ?? 0);
  const all = ["low", "medium", "high", "xhigh", "max"];
  if (family === "fable" || family === "mythos") return all;
  if (version >= 500) {
    // The newest ones cannot stop thinking.
    return version >= (family === "opus" ? 505 : 506) ? all : ["none", ...all];
  }
  if (version >= 406 && family !== "haiku") {
    return version >= 407 ? ["none", ...all] : ["none", "low", "medium", "high", "max"];
  }
  return version >= 307 ? ["none", "low", "medium", "high"] : [];
}

function tableReasoningEffortOptions(
  binding: string | null | undefined,
  model: string | null | undefined,
  current: string,
): ReasoningEffortOption[] {
  const canonical = (binding ?? "").trim().toLowerCase().replaceAll("-", "_");
  const provider = PROVIDER_ALIASES[canonical] ?? canonical;
  const modelName = (model ?? "").trim().toLowerCase();

  if (provider === "gemini" || modelName.includes("gemini")) {
    if (
      modelName.includes("gemini-3") ||
      modelName.includes("gemini-2.5-pro")
    ) {
      return options(["minimal", "low", "medium", "high"], current);
    }
    if (modelName.includes("gemini-2.5")) {
      return options(["none", "low", "medium", "high"], current);
    }
    return options(["low", "medium", "high"], current);
  }

  if (
    provider === "anthropic" ||
    provider === "custom_anthropic" ||
    modelName.includes("claude")
  ) {
    return options(claudeEfforts(modelName), current);
  }

  if (
    (OPENAI_PROVIDERS.has(provider) || provider === "custom" || provider === "zhipu") &&
    (modelName === "glm-5.3" || modelName.endsWith("/glm-5.3"))
  ) {
    // GLM-5.3 always thinks; older GLM families have different controls.
    // https://docs.bigmodel.cn/cn/guide/models/text/glm-5.3
    return options(["low", "high", "max"], current);
  }

  if (provider === "custom") {
    // A user-supplied OpenAI-compatible endpoint may route to any upstream
    // model, so expose the common cross-gateway levels and let Auto handle
    // providers without an explicit control.
    return options(["none", "low", "medium", "high"], current);
  }

  if (provider === "deepseek" && /deepseek-(?:flash|pro|v\d)/.test(modelName)) {
    // DeepSeek's own service: thinking off, or one of three strengths.
    // https://api-docs.deepseek.com/guides/thinking_mode (read 2026-12-22)
    return options(["none", "low", "high", "max"], current);
  }

  if (BINARY_THINKING_PROVIDERS.has(provider)) {
    const supported =
      provider === "minimax" ||
      includesAny(modelName, [
        "deepseek-reasoner",
        "deepseek-v4-pro",
        "qwen3",
        "qwen-3",
        "qwq",
        "qwen-plus",
      ]);
    if (supported) {
      return options(["minimal", "high"], current);
    }
    if (BINARY_THINKING_PROVIDERS.has(provider)) {
      // Deliberately no selector for the rest — VolcEngine/BytePlus thinking
      // models are switched on by the backend from the spec's
      // reasoning_model_patterns, so an explicit per-model choice here would
      // duplicate a decision the registry already owns.
      return options([], current);
    }
  }

  if (OPENAI_PROVIDERS.has(provider)) {
    // Only the API-key `openai`/`azure_openai` bindings reach this; a managed
    // Codex (OAuth) model is driven by the live
    // `codex_supported_reasoning_levels` from the account catalog instead.
    return options(openAiReasoningEfforts(modelName), current);
  }

  return options([], current);
}

/** Whether a question is read at "medium" although "low" was chosen: with
 *  tools at hand GPT-6 does not think at all at "low" (ADR 0093). Keep in step
 *  with `effort_with_tools()` in `deeptutor/services/llm/openai_models.py`. */
export function readsQuestionsAtMedium(
  binding: string | null | undefined,
  model: string | null | undefined,
  effort: string | null | undefined,
): boolean {
  const canonical = (binding ?? "").trim().toLowerCase().replaceAll("-", "_");
  const version = /(?<![a-z0-9])gpt-(\d{1,2})(?!\d)/.exec((model ?? "").toLowerCase());
  return (
    ["openai", "azure_openai", "openai_codex"].includes(
      PROVIDER_ALIASES[canonical] ?? canonical,
    ) &&
    effort === "low" &&
    Number(version?.[1] ?? 0) >= 6
  );
}

/** What OpenAI's models accept, read from OpenAI's own answers on 2026-12-22.
 *  Keep in step with `deeptutor/services/llm/openai_models.py` (ADR 0057): a
 *  level that a model refuses ends the request with an error. */
export function openAiReasoningEfforts(modelName: string): string[] {
  const name = modelName.toLowerCase();
  if (name.endsWith("chat-latest")) return ["medium"];
  const match =
    /(?<![a-z0-9])gpt-(\d{1,2})(?:\.(\d{1,2}))?(?![\d.])/.exec(name);
  if (!match) {
    if (/(?<![a-z0-9])o[134](?![a-z0-9])/.test(name)) {
      return ["low", "medium", "high"];
    }
    return name.includes("codex") ? ["low", "medium", "high", "xhigh"] : [];
  }
  const version = Number(match[1]) * 100 + Number(match[2] ?? 0);
  if (version < 500) return [];
  if (/-pro(?![a-z])/.test(name)) {
    return version === 500 ? ["high"] : ["medium", "high", "xhigh"];
  }
  if (version === 500) {
    return name.includes("codex")
      ? ["low", "medium", "high"]
      : ["minimal", "low", "medium", "high"];
  }
  if (version === 501) return ["none", "low", "medium", "high"];
  if (version < 506) return ["none", "low", "medium", "high", "xhigh"];
  const levels = ["none", "low", "medium", "high", "xhigh", "max"];
  // From GPT-6.1 on, only the small models can answer without thinking first.
  return version >= 601 && !/luna|terra/.test(name) ? levels.slice(1) : levels;
}

export function reasoningEffortOptionsFromSupportedLevels(
  values: readonly string[],
): ReasoningEffortOption[] {
  const supported = [
    ...new Set(values.map((value) => value.trim()).filter(Boolean)),
  ];
  return options(supported, "");
}

export function setModelReasoningEffort(
  model: { reasoning_effort?: string },
  value: string,
): void {
  const normalized = value.trim();
  if (normalized) {
    model.reasoning_effort = normalized;
  } else {
    delete model.reasoning_effort;
  }
}
