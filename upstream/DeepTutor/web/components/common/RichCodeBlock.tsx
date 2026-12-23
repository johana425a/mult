"use client";

import { memo, useEffect, useState } from "react";
import { Check, Copy, TriangleAlert } from "lucide-react";
import { useTranslation } from "react-i18next";
import { Prism as SyntaxHighlighter } from "react-syntax-highlighter";

import {
  getCodeBlockTheme,
  getCodeBlockThemeBackground,
} from "./code-block-themes";
import { useAppShell } from "../../context/AppShellContext";
import { copyText } from "@/lib/clipboard";

const MONOSPACE =
  'ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, "Liberation Mono", "Courier New", monospace';

const PLAIN_LANGS = new Set(["", "text", "txt", "plain", "plaintext", "none"]);
const DEFAULT_CODE_BLOCK_BACKGROUND = "#1f2937";
const DEFAULT_CODE_BLOCK_FOREGROUND = "#e5e7eb";

function getCodeBlockThemeForeground(
  style: Record<string, React.CSSProperties>,
): string | undefined {
  const codeStyle = style['code[class*="language-"]'];
  if (codeStyle && typeof codeStyle.color === "string") {
    return codeStyle.color;
  }

  const preStyle = style['pre[class*="language-"]'];
  if (preStyle && typeof preStyle.color === "string") {
    return preStyle.color;
  }

  return undefined;
}

/** Copies the source as written, without line numbers or added wrapping. */
function CopyCodeButton({ raw }: { raw: string }) {
  const { t } = useTranslation();
  const [state, setState] = useState<"idle" | "copied" | "failed">("idle");
  useEffect(() => {
    if (state === "idle") return;
    const timer = setTimeout(() => setState("idle"), 1600);
    return () => clearTimeout(timer);
  }, [state]);
  const label =
    state === "copied"
      ? t("Copied")
      : state === "failed"
        ? t("Could not copy")
        : t("Copy code");
  const Icon =
    state === "copied" ? Check : state === "failed" ? TriangleAlert : Copy;
  return (
    <button
      type="button"
      onClick={() =>
        void copyText(raw).then(
          () => setState("copied"),
          () => setState("failed"),
        )
      }
      className="inline-flex items-center gap-1 rounded-md px-1.5 py-1 text-[11px] font-medium normal-case tracking-normal opacity-80 transition-opacity hover:bg-[color-mix(in_srgb,currentColor_12%,transparent)] hover:opacity-100 focus-visible:opacity-100"
    >
      <Icon size={13} aria-hidden="true" />
      <span aria-live="polite">{label}</span>
    </button>
  );
}

// Colouring code is the dearest part of an answer. While an answer is written
// its text is drawn many times over, so a block whose code did not change must
// not be coloured again.
export default memo(function RichCodeBlock({
  raw,
  lang,
  className,
}: {
  raw: string;
  lang: string;
  className?: string;
}) {
  const { codeBlockTheme, codeBlockShowLineNumbers, codeBlockWrapLongLines } =
    useAppShell();
  const normalizedLang = (lang || "").toLowerCase();
  const isPlain = PLAIN_LANGS.has(normalizedLang);
  const syntaxTheme = getCodeBlockTheme(codeBlockTheme);
  const backgroundColor =
    getCodeBlockThemeBackground(syntaxTheme) ?? DEFAULT_CODE_BLOCK_BACKGROUND;
  const textColor =
    getCodeBlockThemeForeground(syntaxTheme) ?? DEFAULT_CODE_BLOCK_FOREGROUND;
  const syntaxLanguage = isPlain ? "text" : normalizedLang;

  return (
    <div
      className={`md-code-block group/code relative overflow-hidden rounded-xl border border-[var(--border)] ${
        className || ""
      }`}
      style={{ backgroundColor, color: textColor }}
    >
      {isPlain ? (
        // No language to name, so no bar: the button lies over the corner and
        // shows while the block is pointed at or the button has the focus.
        <div
          className="absolute right-1.5 top-1.5 rounded-md opacity-0 transition-opacity focus-within:opacity-100 group-hover/code:opacity-100 [@media(hover:none)]:opacity-100"
          style={{ backgroundColor }}
        >
          <CopyCodeButton raw={raw} />
        </div>
      ) : (
        <div className="flex items-center justify-between border-b border-[var(--border)] py-1 pl-3 pr-1.5 text-[11px] font-medium uppercase tracking-wider">
          <span className="opacity-80">{normalizedLang}</span>
          <CopyCodeButton raw={raw} />
        </div>
      )}
      <SyntaxHighlighter
        language={syntaxLanguage}
        style={syntaxTheme}
        PreTag="pre"
        customStyle={{
          margin: 0,
          borderRadius: 0,
          background: backgroundColor,
          color: textColor,
          padding: "1rem",
          fontSize: "0.875rem",
          lineHeight: "1.7",
          overflowX: codeBlockWrapLongLines ? "hidden" : "auto",
          whiteSpace: codeBlockWrapLongLines ? "pre-wrap" : "pre",
          wordWrap: codeBlockWrapLongLines ? "break-word" : "normal",
        }}
        codeTagProps={{
          className: "md-code-block__code",
          style: {
            fontFamily: MONOSPACE,
            ...(codeBlockWrapLongLines ? { wordWrap: "break-word" } : {}),
          },
        }}
        showLineNumbers={codeBlockShowLineNumbers}
        wrapLongLines={codeBlockWrapLongLines}
        // react-syntax-highlighter's highlight.js forces `display:flex` onto
        // each per-line span when BOTH wrapLongLines and showLineNumbers are
        // on (so the line-number gutter can align in a column). That flex
        // layout makes each token span a flex item with the default
        // `min-width:auto`, which cannot shrink below content size — so a
        // long unbreakable token overflows the line wrapper and defeats
        // `overflow-wrap:break-word` set on <pre>/<code>. Overriding the
        // per-line wrapper back to `display:block` lets the tokens flow as
        // normal inline content, where `overflow-wrap:break-word` can
        // actually break long tokens.
        lineProps={
          codeBlockWrapLongLines && codeBlockShowLineNumbers
            ? { style: { display: "block" } }
            : undefined
        }
      >
        {raw}
      </SyntaxHighlighter>
    </div>
  );
});
