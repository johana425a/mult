"use client";

import Link from "next/link";
import { useTranslation } from "react-i18next";

/** Below the title of a page whose items are shared out to workspaces. */
export function ResourceLibraryNote() {
  const { t } = useTranslation();
  return (
    <p className="text-[12.5px] text-[var(--muted-foreground)]">
      {t("Account resource library. Manage resources here and assign them to workspaces in Settings.")}{" "}
      <Link className="underline" href="/settings#workspace">
        {t("Workspaces")}
      </Link>
    </p>
  );
}
