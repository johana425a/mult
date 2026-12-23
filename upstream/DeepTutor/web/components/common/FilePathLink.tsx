"use client";

import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";

import { InlineFileCard, useInlineFileCardContext } from "@/components/common/InlineFileCard";
import { copyText } from "@/lib/clipboard";
import { notify } from "@/lib/notifications";
import { Tooltip } from "@/shared/ui/Tooltip";

/**
 * A file the model linked by its path (see `lib/markdown-file-link`).
 *
 * A file of this message opens in the viewer. Any other path is text the
 * learner can use elsewhere, so a click copies it; the page stays.
 */
export function FilePathLink({ path, children }: { path: string; children?: ReactNode }) {
  const { t } = useTranslation();
  const files = useInlineFileCardContext()?.files ?? [];
  const names = new Set(
    files
      .map((file) => (file.origin === "workspace" ? file.relative_path : file.filename))
      .filter((name) => name && `/${path.replace(/\\/g, "/")}`.endsWith(`/${name}`)),
  );
  if (names.size === 1) return <InlineFileCard name={[...names][0]!} fallback={children} />;

  const copy = () =>
    copyText(path).then(
      () => notify(t("File location copied.")),
      () => notify(t("The file location could not be copied."), { tone: "error" }),
    );
  return (
    <Tooltip label={t("Copy the location: {{path}}", { path })}>
      <button
        type="button"
        onClick={() => void copy()}
        className="inline max-w-full break-words text-left align-baseline text-[var(--primary)] underline decoration-dotted decoration-[var(--primary)]/40 underline-offset-2 transition-colors hover:decoration-[var(--primary)]"
      >
        {children}
      </button>
    </Tooltip>
  );
}
