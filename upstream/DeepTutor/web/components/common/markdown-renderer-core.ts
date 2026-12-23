import React from "react";
import type { Options } from "react-markdown";
import remarkCjkFriendly from "remark-cjk-friendly";
import remarkGfm from "remark-gfm";

/**
 * How every answer, note and draft is read as Markdown.
 *
 * Only two tildes cross out: with one, "37~42 ℃，pH 5~9" became "3742 ℃，pH 59"
 * with a line through its middle. Without the second plugin `**重点：**内容` shows
 * its asterisks: the marker stands between a full-width mark and a letter, which
 * plain Markdown does not accept as an end of emphasis.
 */
export const MARKDOWN_READING: NonNullable<Options["remarkPlugins"]> = [
  [remarkGfm, { singleTilde: false }],
  remarkCjkFriendly,
];

export function extractMarkdownText(children: React.ReactNode): string {
  return React.Children.toArray(children)
    .map((child) => {
      if (typeof child === "string" || typeof child === "number") {
        return String(child);
      }
      if (React.isValidElement<{ children?: React.ReactNode }>(child)) {
        return extractMarkdownText(child.props.children);
      }
      return "";
    })
    .join("");
}

/**
 * An answer has no working form. The words on its buttons and in its fields
 * are part of the text all the same.
 */
const wordsOnly = ({ children }: { children?: React.ReactNode }) =>
  React.createElement("span", null, children);

export const FORM_CONTROLS = {
  button: wordsOnly,
  select: wordsOnly,
  option: wordsOnly,
  textarea: wordsOnly,
};

export function markdownHeadingId(
  children: React.ReactNode,
): string | undefined {
  const text = extractMarkdownText(children)
    .toLowerCase()
    .replace(/[^\w\s-]/g, "")
    .replace(/\s+/g, "-");
  return text || undefined;
}

export function hasRenderableMarkdownChildren(
  children: React.ReactNode,
): boolean {
  return (
    extractMarkdownText(children).replace(/[\s\u200B-\u200D\uFEFF]/g, "")
      .length > 0
  );
}

export function hasRenderableDetailsBody(
  children: React.ReactNode,
): boolean {
  return React.Children.toArray(children).some((child) => {
    if (typeof child === "string" || typeof child === "number") {
      return String(child).replace(/[\s\u200B-\u200D\uFEFF]/g, "").length > 0;
    }
    if (!React.isValidElement(child)) return false;
    return !(
      typeof child.type === "string" &&
      child.type.toLowerCase() === "summary"
    );
  });
}

export function stripLeadingMarkdownHashes(
  children: React.ReactNode,
): React.ReactNode {
  const values = React.Children.toArray(children);
  if (values.length > 0 && typeof values[0] === "string") {
    const cleaned = values[0].replace(/^#{1,6}\s+/, "");
    if (cleaned !== values[0]) return [cleaned, ...values.slice(1)];
  }
  return children;
}
