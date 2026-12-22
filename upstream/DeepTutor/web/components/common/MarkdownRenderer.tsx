"use client";

// Modified for DeepSteam on 2026-12-22: the markdown parser loads as its own
// chunk, so pages that list messages do not ship it in their first scripts.
import { lazy, Suspense } from "react";
import dynamic from "next/dynamic";
import { hasMarkdownMath } from "@/lib/latex";
import { PartBoundary } from "@/shared/ui/PartBoundary";
import type { MarkdownRendererProps } from "./markdown-renderer-types";

const loadSimpleMarkdownRenderer = () => import("./SimpleMarkdownRenderer");
const SimpleMarkdownRenderer = lazy(loadSimpleMarkdownRenderer);
// Start fetching as soon as a page that renders markdown is evaluated; the
// chunk is normally ready before the first message is shown.
if (typeof window !== "undefined") void loadSimpleMarkdownRenderer().catch(() => undefined);

/** The same words, unformatted: until the parser chunk arrives, and for a text
 *  that cannot be formatted at all (ADR 0066). */
function PlainMarkdown({ content, className }: Pick<MarkdownRendererProps, "content" | "className">) {
  return (
    <div className={className}>
      <p className="whitespace-pre-wrap break-words text-[var(--foreground)]">{content}</p>
    </div>
  );
}

export type { MarkdownRendererProps } from "./markdown-renderer-types";

const RichMarkdownRenderer = dynamic(() => import("./RichMarkdownRenderer"), {
  ssr: false,
});

function detectCodeContent(content: string): boolean {
  // Match any opening triple-backtick, even before the language identifier
  // arrives. Otherwise streaming flips Simple→Rich the moment the language
  // tag lands a few tokens after the fence.
  return /```/.test(content);
}

function detectMermaidContent(content: string): boolean {
  // editor.md style ```flow / ```seq / ```sequence fences are converted to
  // mermaid by processMarkdownContent, so they need to enable the mermaid path
  // as well. Otherwise the converted blocks fall through to the code renderer.
  return /```(?:mermaid|flow|seq|sequence)\b/i.test(content);
}

function detectHtmlContent(content: string): boolean {
  return /<\/?[A-Za-z][\w:-]*(\s|>)/.test(content);
}

export default function MarkdownRenderer(props: MarkdownRendererProps) {
  return (
    <PartBoundary
      part="formatted text"
      content={props.content}
      fallback={<PlainMarkdown content={props.content} className={props.className} />}
    >
      <FormattedMarkdown {...props} />
    </PartBoundary>
  );
}

function FormattedMarkdown({
  content,
  className = "",
  variant = "default",
  enableMath,
  enableCode,
  enableMermaid,
  enableImages,
  allowHtml,
  trackSourceLines,
}: MarkdownRendererProps) {
  const resolvedEnableMath = enableMath ?? hasMarkdownMath(content);
  const resolvedEnableCode = enableCode ?? detectCodeContent(content);
  const resolvedEnableMermaid = enableMermaid ?? detectMermaidContent(content);
  const resolvedAllowHtml = allowHtml ?? detectHtmlContent(content);
  // Detection above is intentionally monotonic — once any of the rich
  // triggers fire, more tokens never un-fire them. Combined with the
  // append-only nature of streaming content this gives us a stable
  // Simple→Rich one-way transition (the Rich subtree mounts once and
  // stays). No additional lock state is needed.
  //
  // `trace` is not excluded. It used to be, which pinned every trace bubble to
  // the Simple renderer and left `RichMarkdownRenderer`'s whole `trace` branch
  // unreachable — so a tutoring round that reasoned in formulas printed raw
  // `$y'' + 2y' + 5y = 0$` at the reader. The trigger is the content, not the
  // surface: a trace bubble with no math still takes the cheap path.
  const shouldUseRich =
    trackSourceLines ||
    resolvedEnableMath ||
    resolvedEnableCode ||
    resolvedEnableMermaid ||
    resolvedAllowHtml;

  if (!shouldUseRich) {
    return (
      <Suspense fallback={<PlainMarkdown content={content} className={className} />}>
        <SimpleMarkdownRenderer
          content={content}
          className={className}
          variant={variant}
        />
      </Suspense>
    );
  }

  return (
    <RichMarkdownRenderer
      content={content}
      className={className}
      variant={variant}
      enableMath={resolvedEnableMath}
      enableCode={resolvedEnableCode}
      enableMermaid={resolvedEnableMermaid}
      enableImages={enableImages}
      allowHtml={resolvedAllowHtml}
      trackSourceLines={trackSourceLines}
    />
  );
}
