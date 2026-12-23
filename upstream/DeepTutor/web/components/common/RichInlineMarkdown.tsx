"use client";

import "katex/dist/katex.min.css";
import React, { memo, useEffect, useState } from "react";
import ReactMarkdown from "react-markdown";
import { processLatexContent } from "@/lib/latex";
import { loadMathPlugins } from "@/lib/markdown-math";
import { MARKDOWN_READING } from "./markdown-renderer-core";

type Plugins = {
  remarkMath?: unknown;
  rehypeKatex?: unknown;
};

/**
 * Phrasing-only components.
 *
 * The host is frequently a `<button>` or a `<span>`, whose content model is
 * phrasing content — a `<p>` there is invalid markup and drags the block
 * spacing of the surrounding renderer in with it. Paragraphs and headings
 * therefore collapse to their children, and the block constructs a one-line
 * question cannot contain are simply not overridden: react-markdown will not
 * produce them from the inline grammar these strings use.
 */
const COMPONENTS = {
  p: ({ children }: { children?: React.ReactNode }) => <>{children}</>,
  h1: ({ children }: { children?: React.ReactNode }) => (
    <strong>{children}</strong>
  ),
  h2: ({ children }: { children?: React.ReactNode }) => (
    <strong>{children}</strong>
  ),
  h3: ({ children }: { children?: React.ReactNode }) => (
    <strong>{children}</strong>
  ),
  code: ({ children }: { children?: React.ReactNode }) => (
    <code className="rounded bg-[color-mix(in_srgb,var(--foreground)_8%,transparent)] px-1 py-px font-mono text-[0.92em]">
      {children}
    </code>
  ),
  a: ({ children }: { children?: React.ReactNode }) => (
    <span className="underline underline-offset-2">{children}</span>
  ),
  // A question stem is one line; a hard break inside it should not open a
  // block box the card then has to lay out around.
  br: () => <span> </span>,
} as const;

function RichInlineMarkdown({ content }: { content: string }) {
  const [plugins, setPlugins] = useState<Plugins>({});

  useEffect(() => {
    let cancelled = false;
    void (async () => {
      const loaded = await loadMathPlugins();
      if (!cancelled) setPlugins(loaded);
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  const remarkPlugins: any[] = [...MARKDOWN_READING];
  if (plugins.remarkMath) remarkPlugins.push(plugins.remarkMath);
  const rehypePlugins: any[] = plugins.rehypeKatex ? [plugins.rehypeKatex] : [];

  return (
    <ReactMarkdown
      remarkPlugins={remarkPlugins}
      rehypePlugins={rehypePlugins}
      components={COMPONENTS as any}
    >
      {processLatexContent(content)}
    </ReactMarkdown>
  );
}

/** The same text is the same drawing: a list does not read its formulas anew for one tick. */
export default memo(RichInlineMarkdown);
