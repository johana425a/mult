/**
 * What a planning step says to the reader.
 *
 * Quiz and research plans are written as JSON for the program. The activity
 * list showed that JSON as it was; it now shows the plan's own sentence and
 * its topics. Text that is no JSON is returned unchanged.
 */
const LIST_KEYS = ["templates", "sub_topics", "sections", "ideas", "questions", "steps"];
const TITLE_KEYS = ["title", "topic", "goal", "question", "name"];
const DETAIL_KEYS = ["overview", "intent", "description"];

type Fields = Record<string, unknown>;

function isFields(value: unknown): value is Fields {
  return !!value && typeof value === "object" && !Array.isArray(value);
}

function firstText(fields: Fields, keys: string[]): string {
  for (const key of keys) {
    const value = fields[key];
    if (typeof value === "string" && value.trim()) return value.trim();
  }
  return "";
}

export function planText(text: string): string {
  const body = text
    .trim()
    .replace(/^`{1,2}[A-Z_]+`{1,2}\s*/, "")
    .replace(/^```(?:json)?\s*/i, "")
    .replace(/\s*```$/, "");
  if (!/^[[{]/.test(body)) return text;
  let plan: unknown;
  try {
    plan = JSON.parse(body);
  } catch {
    // Still being written, or cut off: half a JSON object helps nobody.
    return /^(?:\{\s*(?:"|$)|\[\s*(?:[{"]|$))/.test(body) ? "" : text;
  }
  if (isFields(plan) && isFields(plan.plan)) plan = plan.plan;
  const fields = isFields(plan) ? plan : {};
  const items = Array.isArray(plan)
    ? plan
    : (LIST_KEYS.map((key) => fields[key]).find(Array.isArray) ?? []);
  const lines = (items as unknown[]).flatMap((item) => {
    if (typeof item === "string" && item.trim()) return [`- ${item.trim()}`];
    if (!isFields(item)) return [];
    const title = firstText(item, TITLE_KEYS);
    const detail = firstText(item, DETAIL_KEYS);
    return title ? [`- ${title}${detail ? `\n  ${detail}` : ""}`] : [];
  });
  return [firstText(fields, ["title", "analysis", "summary"]), lines.join("\n")]
    .filter(Boolean)
    .join("\n\n");
}
