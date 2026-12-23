"use client";

import Link from "next/link";
import {
  ArrowLeft,
  BookOpen,
  Bot,
  ClipboardList,
  Layers,
  Library,
  ListChecks,
  MessageSquare,
  NotebookPen,
  PenLine,
  UserRound,
  type LucideIcon,
} from "lucide-react";
import { useTranslation } from "react-i18next";

/**
 * What the memory pages call their parts (ADR 0089). Addresses, stored files
 * and the API keep "L1", "L2" and "L3"; a learner reads only these names.
 */
export type MemoryLayer = "L1" | "L2" | "L3";

export const MEMORY_LAYERS: Record<
  MemoryLayer,
  { href: string; icon: LucideIcon; name: string }
> = {
  L3: { href: "/memory/l3", icon: UserRound, name: "About you" },
  L2: { href: "/memory/l2", icon: ListChecks, name: "Key points" },
  L1: { href: "/memory/l1", icon: Layers, name: "Study records" },
};

/** From what is known about the learner down to the records it comes from. */
export const LAYER_ORDER = ["L3", "L2", "L1"] as const;

export type MemorySurface =
  "chat" | "notebook" | "quiz" | "kb" | "book" | "partner" | "cowriter";

export interface MemoryNavEntry<Key extends string = string> {
  key: Key;
  label: string;
  icon: LucideIcon;
}

export const SURFACE_NAV: MemoryNavEntry<MemorySurface>[] = [
  { key: "chat", icon: MessageSquare, label: "Chat" },
  { key: "notebook", icon: NotebookPen, label: "Notebook" },
  { key: "quiz", icon: ClipboardList, label: "Question bank" },
  { key: "kb", icon: BookOpen, label: "Knowledge base" },
  { key: "book", icon: Library, label: "Book" },
  { key: "partner", icon: Bot, label: "Partner" },
  { key: "cowriter", icon: PenLine, label: "Co-writer" },
];

/** The way back, the name of the open page, and the two other layers. */
export function MemoryPageBar({
  layer,
  label,
}: {
  layer: MemoryLayer;
  label: string;
}) {
  const { t } = useTranslation();
  const { icon: Icon, name } = MEMORY_LAYERS[layer];
  return (
    <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-2">
      <div className="flex min-w-0 items-center gap-2 text-[12.5px]">
        <Link
          href="/memory"
          className="inline-flex shrink-0 items-center gap-1 rounded-md px-2 py-1 text-[var(--muted-foreground)] transition hover:bg-[var(--muted)] hover:text-[var(--foreground)]"
        >
          <ArrowLeft className="h-3.5 w-3.5" />
          {t("Memory")}
        </Link>
        <span className="text-[var(--muted-foreground)]">/</span>
        <span className="inline-flex shrink-0 items-center gap-1.5 text-[var(--foreground)]">
          <Icon className="h-3.5 w-3.5" />
          {t(name)}
        </span>
        <span className="text-[var(--muted-foreground)]">/</span>
        <h1 className="truncate font-medium text-[var(--foreground)]">
          {label}
        </h1>
      </div>
      <nav
        aria-label={t("Memory")}
        className="flex items-center gap-0.5 rounded-full border border-[var(--border)] bg-[var(--card)] p-0.5"
      >
        {LAYER_ORDER.map((key) => {
          const { href, icon: LayerIcon, name: layerName } = MEMORY_LAYERS[key];
          const active = key === layer;
          return (
            <Link
              key={key}
              href={href}
              aria-current={active ? "page" : undefined}
              className={
                "inline-flex items-center gap-1 rounded-full px-2.5 py-0.5 text-[11.5px] transition " +
                (active
                  ? "bg-[var(--muted)] font-medium text-[var(--foreground)]"
                  : "text-[var(--muted-foreground)] hover:bg-[var(--muted)]/60 hover:text-[var(--foreground)]")
              }
            >
              <LayerIcon className="h-3 w-3" />
              {t(layerName)}
            </Link>
          );
        })}
      </nav>
    </div>
  );
}
