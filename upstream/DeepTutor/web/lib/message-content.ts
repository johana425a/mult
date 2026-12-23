export type MessageContentItem = {
  type: string;
  text?: string;
  content?: string;
  message?: string;
  url?: string;
  alt?: string;
};

export type RawMessageContent = unknown;

function stringifyObject(value: Record<string, unknown>): string {
  try {
    return JSON.stringify(value);
  } catch {
    return String(value);
  }
}

function normalizeObjectContent(item: Record<string, unknown>): string {
  for (const key of ["text", "content", "message", "alt"]) {
    const value = item[key];
    if (typeof value === "string" && value) return value;
  }
  if (item.type === "image" || item.type === "image_url") return "[image]";
  return stringifyObject(item);
}

export function normalizeMessageContent(content: RawMessageContent): string {
  if (content == null) return "";
  if (typeof content === "string") return content;
  if (Array.isArray(content)) {
    return content
      .map((item) => {
        if (!item || typeof item !== "object") return String(item);
        return normalizeObjectContent(item as Record<string, unknown>);
      })
      .filter(Boolean)
      .join(" ");
  }
  if (typeof content === "object") {
    return normalizeObjectContent(content as Record<string, unknown>);
  }
  return String(content);
}

export function truncateText(text: string, maxLength: number = 100): string {
  if (!text) return "";
  if (text.length <= maxLength) return text;
  return text.substring(0, maxLength) + "…";
}

/**
 * A message in one line, for a list: the marks of its Markdown would stand
 * there as punctuation. No parser. What it does not know stays as written.
 */
export function plainLine(content: RawMessageContent, maxLength: number = 140): string {
  const line = normalizeMessageContent(content)
    .replace(/```[\s\S]*?(```|$)/g, " ")
    .replace(/`([^`\n]*)`/g, "$1")
    .replace(/^\s{0,3}(#{1,6}|[-*+]|>)\s+/gm, "")
    .replace(/\[([^\]\n]+)\]\((?:[^()\n]|\([^()\n]*\))*\)/g, "$1")
    .replace(/(?<![0-9A-Za-z)])\*\*|\*\*(?![0-9A-Za-z(])/g, "")
    .replace(/(^|[^\w*])\*(?=\S)([^*\n]*\S)\*(?![\w*])/gm, "$1$2")
    .replace(/\s+/g, " ")
    .trim();
  return truncateText(line, maxLength);
}
