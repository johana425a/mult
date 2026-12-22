"use client";

import { useState } from "react";
import { useTranslation } from "react-i18next";
import Tooltip from "@/shared/ui/Tooltip";

/** Where the reader is. A click turns it into a field for another page. */
export function PlaceInput({
  label,
  current,
  total,
  onGo,
}: {
  label: string;
  current: number;
  total: number;
  onGo: (locator: number) => void;
}) {
  const { t } = useTranslation();
  const [draft, setDraft] = useState<string | null>(null);
  if (draft === null) {
    return (
      <Tooltip label={t("Go to…")} className="max-w-full">
        <button
          type="button"
          onClick={() => setDraft(String(current))}
          className="max-w-full truncate rounded px-1 hover:bg-[var(--muted)] hover:text-[var(--foreground)]"
        >
          {label}
        </button>
      </Tooltip>
    );
  }
  return (
    <input
      autoFocus
      inputMode="numeric"
      aria-label={t("Go to, 1 to {{total}}", { total })}
      value={draft}
      onFocus={(event) => event.target.select()}
      onChange={(event) => setDraft(event.target.value.normalize("NFKC").replace(/\D/g, ""))}
      onKeyDown={(event) => {
        if (event.key === "Enter") {
          const wanted = Number(draft);
          if (wanted) onGo(Math.min(wanted, total));
        }
        if (event.key === "Enter" || event.key === "Escape") setDraft(null);
      }}
      onBlur={() => setDraft(null)}
      className="h-6 w-16 rounded border border-[var(--border)] bg-[var(--background)] px-1.5 text-center text-[var(--foreground)] outline-none focus:border-[var(--ring)]"
    />
  );
}
