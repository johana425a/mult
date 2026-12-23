import { fromMarkdown } from "mdast-util-from-markdown";

import type { MessageAttachment } from "@/features/chat/ChatStateAdapter";
import {
  makeFileLinkRemarkPlugin,
  parseAttachmentHref,
} from "@/components/common/InlineFileCard";

/** Files with no visible inline link in the rendered Markdown. Reuse the
 * renderer's remark transform so code examples never hide a download card.
 *
 * Reading the text needs a whole Markdown parser. The conversation page shows
 * every generated file under the message and has no use for it, so this lives
 * apart from the inline links it does use (ADR 0023). */
export function unlinkedGeneratedFiles(
  content: string,
  files: MessageAttachment[],
): MessageAttachment[] {
  if (!files.length) return [];
  const tree = fromMarkdown(content) as unknown as Record<string, unknown>;
  makeFileLinkRemarkPlugin(files)?.()(tree);
  const linked = new Set<string>();
  const visit = (node: Record<string, unknown>): void => {
    if (node.type === "link" || node.type === "image") {
      const name = parseAttachmentHref(node.url as string | undefined);
      if (name) {
        const matching = files.filter(
          (file) =>
            (file.origin === "workspace" ? file.relative_path : file.filename) ===
            name,
        );
        if (matching.length === 1 && matching[0].url) {
          linked.add(matching[0].url);
        }
      }
      return;
    }
    for (const child of (node.children as Record<string, unknown>[] | undefined) ?? []) {
      visit(child);
    }
  };
  visit(tree);
  return files.filter((file) => !file.url || !linked.has(file.url));
}
