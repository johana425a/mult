"use client";

import Link from "next/link";
import { Info } from "lucide-react";
import { useEffect, useState, type MouseEventHandler } from "react";
import Tooltip from "@/shared/ui/Tooltip";

import { fetchDeepSteamVersion } from "@/lib/app-update";
import { PRODUCT_NAME } from "@/lib/product-brand";
import { normalizeVersionTag, releaseName } from "@/lib/version";

interface VersionBadgeProps {
  /** The narrow sidebar has room for an icon only. */
  compact?: boolean;
  onNavigate?: MouseEventHandler<HTMLAnchorElement>;
}

/**
 * Says which DeepSteam is open. A new version is installed beside the old one,
 * so two of them can be on one computer.
 */
export function VersionBadge({ compact = false, onNavigate }: VersionBadgeProps) {
  const [name, setName] = useState("");

  useEffect(() => {
    const controller = new AbortController();
    fetchDeepSteamVersion(controller.signal)
      .then(({ deepsteam_version: version }) =>
        setName(releaseName(version) ?? normalizeVersionTag(version) ?? ""),
      )
      // Without the number the link still opens the page about this app.
      .catch(() => undefined);
    return () => controller.abort();
  }, []);

  const label = `${PRODUCT_NAME} ${name}`.trim();

  return (
    <Tooltip label={label} side="right">
      <Link
        href="/settings/about"
        prefetch={false}
        onClick={onNavigate}
        aria-label={label}
        className="flex h-7 min-w-7 shrink-0 items-center justify-center whitespace-nowrap rounded-lg px-1.5 text-[11px] text-[var(--muted-foreground)] transition-colors hover:bg-background/50 hover:text-[var(--foreground)]"
      >
        {name && !compact ? name : <Info aria-hidden="true" size={15} strokeWidth={1.6} />}
      </Link>
    </Tooltip>
  );
}
