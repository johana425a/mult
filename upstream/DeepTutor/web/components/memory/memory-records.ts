import { plainTextPreview } from "@/lib/plain-text-preview";
import { displaySessionTitle } from "@/lib/session-title";

type Translate = (key: string, values?: Record<string, unknown>) => string;

// A record is kept as the model reads it: its title once more on top, and
// English words before each part. A learner reads their own words for them.
const PARTS: Record<string, string> = {
  user: "You",
  assistant: "Assistant",
  "User query": "You",
  Summary: "Summary",
  Question: "Question",
  "User answer": "Your answer",
  "Correct answer": "Correct answer",
  Explanation: "Explanation",
};
const PART_RE =
  /^(?:### (user|assistant)[ \t]*(?:\n|$)|\*\*(User query|Summary|Question|User answer|Correct answer|Explanation)\*\*: ?)/gm;

export function recordTitle(label: string, t: Translate): string {
  return displaySessionTitle(label, t("New conversation"));
}

export function recordPreview(
  record: { label: string; content: string },
  t: Translate,
  maxLength = 220,
): string {
  const title = /^# (.*)\n+/.exec(record.content);
  const body =
    title && record.label.startsWith(title[1].trim())
      ? record.content.slice(title[0].length)
      : record.content;
  return plainTextPreview(
    body.replace(PART_RE, (_match, role?: string, part?: string) =>
      t("{{part}}: ", { part: t(PARTS[role ?? part ?? ""]) }),
    ),
    maxLength,
  );
}

/** Text that stands for itself inside a Markdown link. */
export function asMarkdownText(text: string): string {
  return text.replace(/[\\`*_{}[\]<>$|~]/g, "\\$&").replace(/\s+/g, " ");
}
