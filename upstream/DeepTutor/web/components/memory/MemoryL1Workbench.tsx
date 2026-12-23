"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";

import { apiFetch, apiUrl } from "@/lib/api";
import { L1View } from "@/components/memory/MemorySection";
import {
  MemoryPageBar,
  SURFACE_NAV,
  type MemorySurface as Surface,
} from "@/components/memory/memory-layers";
import styles from "@/components/memory/MemoryPages.module.css";

interface SnapshotResponse {
  surface: Surface;
  entities: unknown[];
  pending_changes: unknown[];
}

export interface MemoryL1WorkbenchProps {
  initialSurface?: Surface;
  initialFocusRef?: string;
}

export default function MemoryL1Workbench({
  initialSurface,
  initialFocusRef,
}: MemoryL1WorkbenchProps) {
  const { t } = useTranslation();
  // ``initialSurface`` and ``initialFocusRef`` seed the picker + entity
  // highlight on first mount. The URL only drives initial state; once the
  // user clicks around the rail it's all local state again.
  const [surface, setSurface] = useState<Surface>(initialSurface || "notebook");
  const [counts, setCounts] = useState<Record<Surface, number>>(
    {} as Record<Surface, number>,
  );
  const [pending, setPending] = useState<Record<Surface, number>>(
    {} as Record<Surface, number>,
  );
  const [focusRef, setFocusRef] = useState<string | null>(
    initialFocusRef ?? null,
  );
  const [toast, setToast] = useState("");

  // Fetch counts + pending badges for the left rail in parallel.
  const loadCounts = useCallback(async () => {
    const entries = await Promise.all(
      SURFACE_NAV.map(async ({ key }) => {
        try {
          const res = await apiFetch(apiUrl(`/api/memory/snapshot/${key}`));
          const data = (await res.json()) as SnapshotResponse;
          return [
            key,
            data?.entities?.length ?? 0,
            data?.pending_changes?.length ?? 0,
          ] as const;
        } catch {
          return [key, 0, 0] as const;
        }
      }),
    );
    setCounts(
      Object.fromEntries(entries.map(([k, n]) => [k, n])) as Record<
        Surface,
        number
      >,
    );
    setPending(
      Object.fromEntries(entries.map(([k, , p]) => [k, p])) as Record<
        Surface,
        number
      >,
    );
  }, []);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void loadCounts();
  }, [loadCounts]);

  // Re-fetch counts when the tab regains focus so the rail stays in sync.
  useEffect(() => {
    const refetch = () => {
      if (typeof document !== "undefined" && document.hidden) return;
      void loadCounts();
    };
    window.addEventListener("focus", refetch);
    document.addEventListener("visibilitychange", refetch);
    return () => {
      window.removeEventListener("focus", refetch);
      document.removeEventListener("visibilitychange", refetch);
    };
  }, [loadCounts]);

  useEffect(() => {
    if (!toast) return;
    const id = setTimeout(() => setToast(""), 2500);
    return () => clearTimeout(id);
  }, [toast]);

  const nicelabel = useMemo(() => {
    const entry = SURFACE_NAV.find((n) => n.key === surface);
    return entry ? t(entry.label) : surface;
  }, [surface, t]);

  return (
    <div className={styles.page}>
      <div className={`${styles.body} ${styles.recordsBody}`}>
        <MemoryPageBar layer="L1" label={nicelabel} />

        <div className={styles.records}>
          <aside className="min-h-0 overflow-y-auto rounded-2xl border border-[var(--border)] bg-[var(--card)] p-2">
            <ul className={styles.list}>
              {SURFACE_NAV.map(({ key, icon: Icon, label }) => {
                const active = key === surface;
                const c = counts[key];
                const p = pending[key];
                return (
                  <li key={key}>
                    <button
                      type="button"
                      aria-current={active ? "true" : undefined}
                      onClick={() => {
                        setSurface(key);
                        setFocusRef(null);
                      }}
                      className={
                        "flex items-center gap-2 rounded-md px-2 py-1.5 text-left text-[12.5px] transition " +
                        (active
                          ? "bg-[var(--muted)] text-[var(--foreground)]"
                          : "text-[var(--muted-foreground)] hover:bg-[var(--muted)]/60 hover:text-[var(--foreground)]")
                      }
                    >
                      <Icon className="h-3.5 w-3.5 shrink-0" />
                      <span className="flex-1 truncate">{t(label)}</span>
                      {p > 0 ? (
                        <span className="rounded-full bg-amber-500/10 px-1.5 py-0.5 text-[10px] text-amber-600 dark:text-amber-400">
                          {t("{{n}} changed", { n: p })}
                        </span>
                      ) : typeof c === "number" ? (
                        <span className="rounded-full bg-[var(--background)] px-1.5 py-0.5 text-[10px] text-[var(--muted-foreground)]">
                          {c}
                        </span>
                      ) : null}
                    </button>
                  </li>
                );
              })}
            </ul>
          </aside>

          {/* Center: snapshot / changes / kb-queries preview */}
          <section
            className={`${styles.content} min-w-0 rounded-2xl border border-[var(--border)] bg-[var(--card)] p-5`}
          >
            <L1View
              surface={surface}
              onSurfaceChange={(s) => {
                setSurface(s as Surface);
                setFocusRef(null);
              }}
              focusRef={focusRef}
              onClearFocus={() => setFocusRef(null)}
              onToast={setToast}
              t={t}
              compact
            />
          </section>
        </div>

        {toast && (
          <div className="self-start rounded-md border border-[var(--primary)]/30 bg-[var(--primary)]/10 px-3 py-1 text-[11.5px] text-[var(--primary)]">
            {toast}
          </div>
        )}
      </div>
    </div>
  );
}
