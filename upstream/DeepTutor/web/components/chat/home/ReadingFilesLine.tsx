"use client";

import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";

/** Most files are read at once; only a slow one needs a line that says so. */
const SHOWN_AFTER_MS = 400;

/** Says under a question box that it waits for a file that is being read. */
export default function ReadingFilesLine({ className }: { className: string }) {
  const { t } = useTranslation();
  const [shown, setShown] = useState(false);

  useEffect(() => {
    const timer = setTimeout(() => setShown(true), SHOWN_AFTER_MS);
    return () => clearTimeout(timer);
  }, []);

  if (!shown) return null;
  return (
    <div
      role="status"
      className={`${className} pb-2 text-[11px] text-[var(--muted-foreground)]`}
    >
      {t("Reading the added files. You can send the question when they are here.")}
    </div>
  );
}
