import { classifyTurnFailure, type LearnerFailureKind } from "./learner-failure";

/** What to check after a failed connection test; the provider's own words stay in the details. */
const ADVICE: Partial<Record<LearnerFailureKind, string>> = {
  setup_needed: "The provider did not accept the API key. Check the key, then test again.",
  usage_limit: "The account has reached its usage limit or has no balance. Check it with the provider.",
  model_missing: "The provider does not know this model. Check the model ID and the address.",
  connection: "The provider could not be reached. Check the address and your network.",
  busy: "The provider is busy right now. Wait a moment, then test again.",
  rejected: "The provider refused the request. Check the model ID, the address and the reasoning effort.",
};

/** The locale key of the line shown for a failed test. */
export function modelTestAdvice(code: unknown, detail: unknown): string {
  const { kind } = classifyTurnFailure({ code, content: detail });
  return ADVICE[kind] ?? "The test did not succeed. The reason is in the test details.";
}
