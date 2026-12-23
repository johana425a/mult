"use client";

import { PageHeader, pageActionClass } from '@/components/layout/FeaturePage'
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { ArrowRight, RefreshCw, Waypoints } from "lucide-react";
import { useTranslation } from "react-i18next";

import { apiFetch, apiUrl } from "@/lib/api";
import MemoryArchivedBanner from "@/components/memory/MemoryArchivedBanner";
import { MEMORY_LAYERS, type MemoryLayer } from "@/components/memory/memory-layers";
import styles from "@/components/memory/MemoryPages.module.css";
import { interfaceLocale } from "@/lib/datetime";
import { calmActionError } from "@/lib/learner-copy";
import { notify } from "@/lib/notifications";

interface DocOverview {
  layer: "L2" | "L3";
  key: string;
  exists: boolean;
  updated_at: string | null;
  entry_count: number;
  backlog: number;
}

interface OverviewResponse {
  docs: DocOverview[];
  backups: string[];
}

interface SnapshotResponse {
  surface: string;
  entities: unknown[];
}

const SURFACES = [
  "chat",
  "notebook",
  "quiz",
  "kb",
  "book",
  "partner",
  "cowriter",
] as const;

const L3_VISIBLE = ["recent", "profile", "scope"] as const;

export default function MemoryHub() {
  const { t } = useTranslation();
  const [overview, setOverview] = useState<OverviewResponse | null>(null);
  const [l1Total, setL1Total] = useState<number | null>(null);
  const [loading, setLoading] = useState(true);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const [ovRes, ...l1Counts] = await Promise.all([
        apiFetch(apiUrl("/api/memory/overview")).then((r) => r.json()),
        ...SURFACES.map((s) =>
          apiFetch(apiUrl(`/api/memory/snapshot/${s}`))
            .then((r) => r.json())
            .then((d: SnapshotResponse) => d?.entities?.length ?? 0)
            .catch(() => 0),
        ),
      ]);
      setOverview(ovRes as OverviewResponse);
      setL1Total(l1Counts.reduce<number>((acc, n) => acc + (n as number), 0));
    } catch (e) {
      notify(calmActionError(e, "load"), { tone: "error" });
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const l2Docs = (overview?.docs || []).filter((d) => d.layer === "L2");
  const l3Docs = (overview?.docs || []).filter(
    (d) => d.layer === "L3" && d.key !== "preferences",
  );
  const l2Total = l2Docs.reduce((acc, d) => acc + d.entry_count, 0);
  const l3Total = l3Docs.reduce((acc, d) => acc + d.entry_count, 0);
  const latestBackup = overview?.backups?.[overview.backups.length - 1] ?? null;

  return (
    <div className="space-y-9">
      <PageHeader
        title={t("Memory")}
        description={t("Key points are picked out of your study records and summed up into what is known about you. To update, open one and press “Start tidying”.")}
        action={
        <div className="flex items-center gap-3 text-[12px] text-[var(--muted-foreground)]">
          <button
            type="button"
            onClick={() => void load()}
            className={pageActionClass('secondary')}
          >
            <RefreshCw
              className={loading ? "h-3 w-3 animate-spin" : "h-3 w-3"}
            />
            {t("Refresh")}
          </button>
          <Link
            href="/settings#memory"
            className={pageActionClass('secondary')}
          >
            {t("Memory settings")}
          </Link>
        </div>
        }
      />

      <div className={styles.cards}>
        <LayerCard
          layer="L3"
          count={overview ? l3Total : null}
          countLabel={t("points in {{n}} areas", {
            n: l3Docs.length || L3_VISIBLE.length,
          })}
          detail={t(
            "What you have been learning, your situation, and what you know already. This is what is read when an answer should fit you.",
          )}
        />
        <LayerCard
          layer="L2"
          count={overview ? l2Total : null}
          countLabel={t("points from {{n}} places", {
            n: l2Docs.length || SURFACES.length,
          })}
          detail={t(
            "Picked out of your chats, notebooks, question bank and so on. Each point names the record it comes from.",
          )}
        />
        <LayerCard
          layer="L1"
          count={l1Total}
          countLabel={t("records")}
          detail={t(
            "Your chats, notes and questions as they are. All key points come from here.",
          )}
        />
      </div>

      <GraphCallout />

      <MemoryArchivedBanner latestBackup={latestBackup} variant="compact" />
    </div>
  );
}

function GraphCallout() {
  const { t } = useTranslation();
  return (
    <Link
      href="/memory/graph"
      className="group relative block overflow-hidden rounded-2xl border border-[var(--border)] bg-[var(--card)] p-6 transition hover:-translate-y-[1px] hover:border-[var(--primary)]/40 hover:shadow-sm"
    >
      <div
        className="pointer-events-none absolute inset-0 opacity-80"
        style={{
          background:
            "radial-gradient(ellipse 60% 80% at 92% 50%, color-mix(in srgb, var(--primary) 16%, transparent), transparent 70%)",
        }}
      />
      <div className="relative flex items-center gap-5">
        <span className="grid h-12 w-12 shrink-0 place-items-center rounded-xl bg-[var(--primary)]/10 text-[var(--primary)]">
          <Waypoints className="h-5 w-5" />
        </span>
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2">
            <h3 className="text-[15px] font-semibold text-[var(--foreground)]">
              {t("Memory graph")}
            </h3>
          </div>
          <p className="mt-1 text-[13px] leading-relaxed text-[var(--muted-foreground)]">
            {t(
              "See where each point comes from: what is known about you in the middle, key points around it, study records outside.",
            )}
          </p>
        </div>
        <ArrowRight className="hidden h-4 w-4 shrink-0 text-[var(--primary)] transition group-hover:translate-x-0.5 md:block" />
      </div>
    </Link>
  );
}

function LayerCard({
  layer,
  count,
  countLabel,
  detail,
}: {
  layer: MemoryLayer;
  /** ``null`` while it is being counted. */
  count: number | null;
  countLabel: string;
  detail: string;
}) {
  const { t } = useTranslation();
  const { href, icon: Icon, name } = MEMORY_LAYERS[layer];
  return (
    <Link
      href={href}
      className="group flex flex-col gap-3 rounded-2xl border border-[var(--border)] bg-[var(--card)] p-5 transition hover:-translate-y-[1px] hover:border-[var(--primary)]/40 hover:shadow-sm"
    >
      <div className="flex items-center gap-3">
        <span className="grid h-9 w-9 shrink-0 place-items-center rounded-lg bg-[var(--primary)]/10 text-[var(--primary)]">
          <Icon className="h-4 w-4" />
        </span>
        <h2 className="min-w-0 flex-1 text-[15px] font-semibold text-[var(--foreground)]">
          {t(name)}
        </h2>
        <ArrowRight className="h-4 w-4 shrink-0 text-[var(--muted-foreground)] transition group-hover:translate-x-0.5 group-hover:text-[var(--primary)]" />
      </div>
      <div className="flex flex-wrap items-baseline gap-x-2">
        <span className="text-[28px] font-semibold tracking-tight text-[var(--foreground)]">
          {count === null ? "…" : count.toLocaleString(interfaceLocale())}
        </span>
        <span className="text-[12px] text-[var(--muted-foreground)]">
          {countLabel}
        </span>
      </div>
      <p className="text-[13px] leading-relaxed text-[var(--muted-foreground)]">
        {detail}
      </p>
    </Link>
  );
}
