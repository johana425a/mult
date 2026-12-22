"use client";

import Link from "next/link";
import { useTranslation } from "react-i18next";

/** An address that leads nowhere, for example a link saved before an update. */
export default function NotFound() {
  const { t } = useTranslation();
  return (
    <main className="flex min-h-screen flex-col items-center justify-center gap-4 px-6 text-center">
      <h1 className="font-serif text-2xl text-[var(--foreground)]">{t("This page does not exist.")}</h1>
      <p className="max-w-md text-sm text-[var(--muted-foreground)]">
        {t("It may have been moved or deleted. Your chats and learning records are not affected.")}
      </p>
      <Link
        href="/chat"
        className="rounded-lg bg-[var(--primary)] px-4 py-2 text-sm font-medium text-[var(--primary-foreground)]"
      >
        {t("Back to home")}
      </Link>
    </main>
  );
}
