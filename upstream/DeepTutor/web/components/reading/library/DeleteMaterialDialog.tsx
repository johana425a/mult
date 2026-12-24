"use client";

import { Loader2 } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { calmActionError } from "@/lib/learner-copy";
import {
  deleteReadingMaterial,
  type ReadingLibraryMaterial,
} from "@/lib/reading-workspace-api";

import { displayUrl } from "./shared";

export function DeleteMaterialDialog({
  material,
  onClose,
  onDeleted,
}: {
  material: ReadingLibraryMaterial;
  onClose: () => void;
  onDeleted: () => Promise<void>;
}) {
  const { t } = useTranslation();
  const [working, setWorking] = useState(false);
  const [error, setError] = useState("");
  const collections = material.collections ?? [];
  // A page that could not be read has only its address.
  const title =
    (material.status === "failed" && displayUrl(material.source_url)) || material.title;

  return (
    <div data-anim="overlay" className="fixed inset-0 z-[110] flex items-center justify-center bg-[var(--overlay)] p-4">
      <div className="w-full max-w-md rounded-xl border border-[var(--border)] bg-[var(--card)] p-5 shadow-lg dark:bg-[var(--popover)]">
        <h2 className="font-serif text-[17px] font-semibold">
          {t("Delete material")}
        </h2>
        <p className="mt-2 text-[12px] leading-relaxed text-[var(--muted-foreground)]">
          {collections.length
            ? t(
                "“{{title}}” is used by {{where}}. Deleting it removes it from those collections, along with its annotations.",
                {
                  title,
                  where: collections.map(row => row.title).join(", "),
                }
              )
            : t("“{{title}}” and its annotations will be deleted.", { title })}
        </p>
        {error && (
          <p className="mt-3 text-[11px] text-[var(--destructive)]">{error}</p>
        )}
        <div className="mt-5 flex justify-end gap-2">
          <button
            type="button"
            onClick={onClose}
            className="h-8 rounded-lg px-3 text-[11.5px] text-[var(--muted-foreground)] hover:bg-[var(--muted)]"
          >
            {t("Cancel")}
          </button>
          <button
            type="button"
            disabled={working}
            onClick={() => {
              setWorking(true);
              setError("");
              void deleteReadingMaterial(material.material_id, material.content_workspace_id ?? "")
                .then(onDeleted)
                .catch(caught =>
                  setError(
                    calmActionError(caught, "delete")
                  )
                )
                .finally(() => setWorking(false));
            }}
            className="inline-flex h-8 items-center gap-1.5 rounded-lg bg-[var(--destructive)] px-3.5 text-[11.5px] font-semibold text-[var(--destructive-foreground)] disabled:opacity-50"
          >
            {working && <Loader2 size={12} className="animate-spin" />}
            {t("Delete")}
          </button>
        </div>
      </div>
    </div>
  );
}
