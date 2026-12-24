import { classifyTurnFailure, type LearnerFailureKind } from "./learner-failure";

/** What to check after a failed connection test; the provider's own words stay in the details. */
const ADVICE: Partial<Record<LearnerFailureKind, string>> = {
  setup_needed: "The provider did not accept the API key. Check the key, then test again.",
  usage_limit: "The account has reached its usage limit or has no balance. Check it with the provider.",
  model_missing: "The provider does not know this model. Check the model ID and the address.",
  connection: "The provider could not be reached. Check the address and your network.",
  busy: "The provider is busy right now. Wait a moment, then test again.",
  address_wrong: "There is no model service at this address. For a chat model it usually ends in /v1, for an embedding service in /embeddings; the address of the provider's website does not work.",
  blocked: "The provider takes no requests from this network location, or the protection of its website stopped the test; the API key is not the reason. Check where your proxy or VPN leads, then test again.",
  no_tools: "This model answers, but it cannot call tools, and DeepSteam needs them for every question. Choose a model that supports tool calling, or turn on tool calling in the program that runs it.",
  window_small: "This model answers, but its context is too small for a question. In Ollama or LM Studio, set the context length to at least 32K, then test again.",
  rejected: "The provider refused the request. Check the model ID, the address and the reasoning effort.",
};

/** The check that runs before a request leaves; its words are written for developers. */
const ADDRESS_PROBLEMS: [RegExp, string][] = [
  [/endpoint URL is empty/i, "This provider has no address yet. Enter it on the provider page, then test again."],
  [/endpoint must (end with|be the full)/i, "This address does not lead to an embedding service. Enter the provider's complete address, usually ending in /embeddings."],
];

/** The locale key of the line shown for a failed test. */
export function modelTestAdvice(code: unknown, detail: unknown, probe?: unknown): string {
  if (probe === "tools")
    return "The model answered the basic request, but the request with tools was blocked. Check whether this connection allows tool calls, then test again.";
  const address = ADDRESS_PROBLEMS.find(([pattern]) => pattern.test(String(detail ?? "")));
  if (address) return address[1];
  const { kind } = classifyTurnFailure({ code, content: detail });
  return ADVICE[kind] ?? "The test did not succeed. The reason is in the test details.";
}

const PREVIEW_REASONS: Record<string, string> = {
  address_missing: "This provider has no address yet. Enter it on the provider page, then test again.",
  address_wrong: "The address answers, but there is no search service behind it. Check the provider's address.",
  key_missing: "This provider needs an API key. Enter it on the provider page, then test again.",
};

/** The locale key for a failed trial of a search, voice, picture or video service; empty when only the general line fits. */
export function servicePreviewAdvice(reason: unknown): string {
  if (typeof reason !== "string") return "";
  if (Object.hasOwn(PREVIEW_REASONS, reason)) return PREVIEW_REASONS[reason];
  return ADVICE[classifyTurnFailure({ code: reason, content: "" }).kind] ?? "";
}
