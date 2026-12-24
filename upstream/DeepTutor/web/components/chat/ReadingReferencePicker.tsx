"use client";

import { calmActionError } from "@/lib/learner-copy";
import { useEffect, useMemo, useState } from "react";
import {
  BookMarked,
  Check,
  ChevronRight,
  Loader2,
  Minus,
  Search,
} from "lucide-react";
import { useTranslation } from "react-i18next";

import PickerHeader from "@/components/common/PickerHeader";
import PickerShell from "@/components/common/PickerShell";
import {
  getMaterial,
  listMaterials,
  type MaterialDetail,
  type MaterialInfo,
} from "@/lib/reading-api";
import { readPages, writePages } from "@/lib/page-list";
import {
  MAX_READING_REFERENCE_MATERIALS,
  MAX_READING_REFERENCE_UNITS,
  countSelectedReadingUnits,
  readingRows,
  readingUnits,
  type SelectedReadingReference,
  type SelectedReadingUnit,
} from "@/lib/reading-references";

interface ReadingReferencePickerProps {
  open: boolean;
  initialReferences: SelectedReadingReference[];
  onClose: () => void;
  onApply: (references: SelectedReadingReference[]) => void;
}

function materialRevision(material: MaterialInfo): number {
  return material.revision ?? 1;
}

const isOf = (material: MaterialInfo) => (reference: SelectedReadingReference) =>
  reference.materialId === material.material_id &&
  reference.revision === materialRevision(material);

/** The chosen pages of a document, which can be written as well as ticked. */
function PagesField({
  count,
  pages,
  onChange,
}: {
  count: number;
  pages: number[];
  onChange: (pages: number[]) => void;
}) {
  const { t } = useTranslation();
  const [draft, setDraft] = useState<string | null>(null);
  return (
    <label className="flex items-center gap-3 text-xs text-[var(--muted-foreground)]">
      <span className="shrink-0">{t("Pages, {{count}} in all", { count })}</span>
      <input
        value={draft ?? writePages(pages, t("source list separator"))}
        placeholder={t("For example 12–30, 45")}
        onChange={(event) => {
          setDraft(event.target.value);
          onChange(readPages(event.target.value, count));
        }}
        onBlur={() => setDraft(null)}
        className="h-9 min-w-0 flex-1 rounded-xl border border-[var(--border)] bg-[var(--card)] px-3 text-[13px] text-[var(--foreground)] outline-none transition focus:border-[var(--primary)]/50 focus:ring-2 focus:ring-[var(--primary)]/15"
      />
    </label>
  );
}

export default function ReadingReferencePicker({
  open,
  initialReferences,
  onClose,
  onApply,
}: ReadingReferencePickerProps) {
  const { t } = useTranslation();
  const [materials, setMaterials] = useState<MaterialInfo[]>([]);
  const [details, setDetails] = useState<Record<string, MaterialDetail>>({});
  const [activeMaterialId, setActiveMaterialId] = useState<string | null>(null);
  const [selected, setSelected] = useState<SelectedReadingReference[]>([]);
  const [query, setQuery] = useState("");
  const [loadingMaterials, setLoadingMaterials] = useState(false);
  const [loadingDetail, setLoadingDetail] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    let mounted = true;
    // Re-seed the draft on every open; Cancel must not mutate the composer.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setSelected(initialReferences);
    setQuery("");
    setError(null);
    setLoadingMaterials(true);
    void listMaterials()
      .then((rows) => {
        if (!mounted) return;
        setMaterials(rows);
        setActiveMaterialId((current) =>
          rows.some((row) => row.material_id === current)
            ? current
            : (rows[0]?.material_id ?? null),
        );
      })
      .catch((cause: unknown) => {
        if (!mounted) return;
        setMaterials([]);
        setError(calmActionError(cause, "load"));
      })
      .finally(() => {
        if (mounted) setLoadingMaterials(false);
      });
    return () => {
      mounted = false;
    };
  }, [initialReferences, open, t]);

  useEffect(() => {
    if (!open || !activeMaterialId || details[activeMaterialId]) return;
    let mounted = true;
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setLoadingDetail(true);
    setError(null);
    void getMaterial(activeMaterialId)
      .then((detail) => {
        if (!mounted) return;
        setDetails((previous) => ({
          ...previous,
          [activeMaterialId]: detail,
        }));
      })
      .catch((cause: unknown) => {
        if (!mounted) return;
        setError(calmActionError(cause, "load"));
      })
      .finally(() => {
        if (mounted) setLoadingDetail(false);
      });
    return () => {
      mounted = false;
    };
  }, [activeMaterialId, details, open, t]);

  const filteredMaterials = useMemo(() => {
    const keyword = query.trim().toLocaleLowerCase();
    if (!keyword) return materials;
    return materials.filter((material) =>
      `${material.title} ${material.filename}`
        .toLocaleLowerCase()
        .includes(keyword),
    );
  }, [materials, query]);

  const activeMaterial =
    materials.find((material) => material.material_id === activeMaterialId) ??
    null;
  const activeDetail = activeMaterialId
    ? (details[activeMaterialId] ?? null)
    : null;
  const selectedCount = countSelectedReadingUnits(selected);
  const units = useMemo(
    () => (activeDetail ? readingUnits(activeDetail, t) : []),
    [activeDetail, t],
  );
  const rows = useMemo(
    () => (activeDetail ? readingRows(activeDetail, t) : []),
    [activeDetail, t],
  );
  const chosen = activeMaterial
    ? (selected.find(isOf(activeMaterial))?.units ?? [])
    : [];
  const chosenLocators = new Set(chosen.map((unit) => unit.locator));
  const allChosen = units.length > 0 && chosen.length === units.length;

  /** From now on these units of the material and no others, as far as they fit. */
  const choose = (material: MaterialInfo, wanted: SelectedReadingUnit[]) => {
    const others = selected.filter((row) => !isOf(material)(row));
    if (wanted.length && others.length >= MAX_READING_REFERENCE_MATERIALS) {
      setError(
        t("You can reference up to {{count}} reading materials at once.", {
          count: MAX_READING_REFERENCE_MATERIALS,
        }),
      );
      return;
    }
    const room = MAX_READING_REFERENCE_UNITS - countSelectedReadingUnits(others);
    setError(
      wanted.length > room
        ? t("A message takes up to {{count}} pages or sections. The rest was not chosen.", {
            count: MAX_READING_REFERENCE_UNITS,
          })
        : null,
    );
    const reference = {
      materialId: material.material_id,
      revision: materialRevision(material),
      materialTitle: material.title || material.filename,
      unit: material.unit,
      units: wanted.slice(0, room),
    } satisfies SelectedReadingReference;
    const place = selected.findIndex(isOf(material));
    const next = [...selected];
    if (place < 0) next.push(reference);
    else next[place] = reference;
    setSelected(next.filter((row) => row.units.length));
  };

  const toggle = (material: MaterialInfo, some: SelectedReadingUnit[]) => {
    const these = new Set(some.map((unit) => unit.locator));
    choose(
      material,
      some.every((unit) => chosenLocators.has(unit.locator))
        ? chosen.filter((unit) => !these.has(unit.locator))
        : [...chosen, ...some.filter((unit) => !chosenLocators.has(unit.locator))],
    );
  };

  return (
    <PickerShell
      open={open}
      onClose={onClose}
      labelledBy="reading-reference-picker-title"
      className="p-4 backdrop-blur-md"
      backdropClass="bg-[var(--background)]/65"
    >
      <div className="surface-card flex h-[78vh] w-[min(64rem,calc(100vw-2rem))] flex-col overflow-hidden rounded-2xl border border-[var(--border)] bg-[var(--card)] text-[var(--card-foreground)] shadow-[0_22px_70px_rgba(0,0,0,0.18)]">
        <PickerHeader
          resourceKind="reading"
          icon={BookMarked}
          titleId="reading-reference-picker-title"
          title={t("Select Reading Sections")}
          subtitle={t(
            "Choose sections from imported reading materials to ground the next answer.",
          )}
          onClose={onClose}
        />

        {error ? (
          <div
            role="alert"
            className="border-b border-amber-500/20 bg-amber-500/8 px-5 py-2.5 text-sm text-amber-700 dark:text-amber-300"
          >
            {error}
          </div>
        ) : null}

        <div className="grid min-h-0 flex-1 grid-cols-1 md:grid-cols-[300px_minmax(0,1fr)]">
          <aside className="flex min-h-0 flex-col border-b border-[var(--border)] bg-[var(--background)]/40 p-4 md:border-b-0 md:border-r">
            <div className="relative mb-3">
              <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-[var(--muted-foreground)]" />
              <input
                value={query}
                onChange={(event) => setQuery(event.target.value)}
                placeholder={t("Search reading materials")}
                className="w-full rounded-xl border border-[var(--border)] bg-[var(--card)] py-2.5 pl-9 pr-3 text-[13px] outline-none transition focus:border-[var(--primary)]/50 focus:ring-2 focus:ring-[var(--primary)]/15"
              />
            </div>
            <div className="min-h-[130px] flex-1 overflow-y-auto rounded-2xl border border-[var(--border)] bg-[var(--card)] md:min-h-0">
              {loadingMaterials ? (
                <div className="flex h-full min-h-[140px] items-center justify-center">
                  <Loader2 className="h-5 w-5 animate-spin text-[var(--muted-foreground)]" />
                </div>
              ) : filteredMaterials.length ? (
                <div className="divide-y divide-[var(--border)]">
                  {filteredMaterials.map((material) => {
                    const active = material.material_id === activeMaterialId;
                    const count =
                      selected.find(
                        (reference) =>
                          reference.materialId === material.material_id &&
                          reference.revision === materialRevision(material),
                      )?.units.length ?? 0;
                    return (
                      <button
                        type="button"
                        key={material.material_id}
                        onClick={() =>
                          setActiveMaterialId(material.material_id)
                        }
                        className={`flex w-full items-center gap-3 px-3 py-3 text-left transition-colors ${
                          active
                            ? "bg-[var(--primary)]/8"
                            : "hover:bg-[var(--muted)]/40"
                        }`}
                      >
                        <BookMarked className="h-4 w-4 shrink-0 text-[var(--muted-foreground)]" />
                        <span className="min-w-0 flex-1">
                          <span className="block truncate text-[13px] font-medium text-[var(--foreground)]">
                            {material.title || material.filename}
                          </span>
                          <span className="mt-0.5 block text-[11px] text-[var(--muted-foreground)]">
                            {material.unit === "page"
                              ? t("{{count}} pages", { count: material.unit_count })
                              : t("{{count}} sections", { count: material.unit_count })}
                          </span>
                        </span>
                        {count > 0 ? (
                          <span className="rounded-full bg-[var(--primary)]/10 px-1.5 py-px text-[9px] font-semibold text-[var(--primary)]">
                            {count}
                          </span>
                        ) : null}
                        <ChevronRight className="h-4 w-4 text-[var(--muted-foreground)]" />
                      </button>
                    );
                  })}
                </div>
              ) : (
                <div className="px-5 py-10 text-center text-[13px] text-[var(--muted-foreground)]">
                  {t("No reading materials found.")}
                </div>
              )}
            </div>
          </aside>

          <section className="min-h-0 overflow-y-auto p-5">
            {!activeMaterial ? (
              <div className="flex h-full items-center justify-center text-sm text-[var(--muted-foreground)]">
                {t("Select a reading material to view sections.")}
              </div>
            ) : loadingDetail && !activeDetail ? (
              <div className="flex h-full items-center justify-center">
                <Loader2 className="h-5 w-5 animate-spin text-[var(--muted-foreground)]" />
              </div>
            ) : activeDetail ? (
              <div className="space-y-4">
                <div className="flex items-start justify-between gap-4">
                  <div className="min-w-0">
                    <h3 className="truncate text-base font-semibold text-[var(--foreground)]">
                      {activeMaterial.title || activeMaterial.filename}
                    </h3>
                    <p className="mt-1 text-sm text-[var(--muted-foreground)]">
                      {activeMaterial.filename}
                    </p>
                  </div>
                  <button
                    type="button"
                    onClick={() => choose(activeMaterial, allChosen ? [] : units)}
                    className="shrink-0 rounded-xl border border-[var(--border)] px-3 py-2 text-xs font-medium text-[var(--foreground)] transition-colors hover:bg-[var(--muted)]"
                  >
                    {allChosen ? t("Clear material") : t("Select all")}
                  </button>
                </div>
                {activeMaterial.unit === "page" ? (
                  <PagesField
                    key={activeMaterial.material_id}
                    count={units.length}
                    pages={[...chosenLocators]}
                    onChange={(pages) =>
                      choose(activeMaterial, pages.map((page) => units[page - 1]))
                    }
                  />
                ) : null}
                <div className="divide-y divide-[var(--border)] overflow-hidden rounded-2xl border border-[var(--border)] bg-[var(--background)]/35">
                  {rows.map((row) => {
                    const count = row.units.filter((unit) => chosenLocators.has(unit.locator)).length;
                    const checked = count === row.units.length || (count > 0 && "mixed");
                    const Mark = checked === "mixed" ? Minus : Check;
                    return (
                      <button
                        type="button"
                        role="checkbox"
                        aria-checked={checked}
                        key={row.key}
                        onClick={() => toggle(activeMaterial, row.units)}
                        style={{ paddingLeft: `${1 + Math.min(row.depth, 4) * 1.25}rem` }}
                        className={`flex w-full items-center gap-3 py-2.5 pr-4 text-left transition-colors ${
                          checked
                            ? "bg-[var(--primary)]/8"
                            : "hover:bg-[var(--muted)]/30"
                        }`}
                      >
                        <span
                          className={`flex h-5 w-5 shrink-0 items-center justify-center rounded-md border transition-colors ${
                            checked
                              ? "border-[var(--primary)] bg-[var(--primary)] text-[var(--primary-foreground)]"
                              : "border-[var(--border)] text-transparent"
                          }`}
                        >
                          <Mark size={12} />
                        </span>
                        <span className="min-w-0 flex-1 text-[13px] font-medium text-[var(--foreground)]">
                          {row.title}
                        </span>
                        {row.title !== row.place ? (
                          <span className="shrink-0 text-[11px] text-[var(--muted-foreground)]">
                            {row.place}
                          </span>
                        ) : null}
                      </button>
                    );
                  })}
                </div>
              </div>
            ) : null}
          </section>
        </div>

        <div className="flex items-center justify-between gap-3 border-t border-[var(--border)] px-5 py-4">
          <div className="text-sm text-[var(--muted-foreground)]">
            {selectedCount
              ? t("{{count}} reading sections selected", {
                  count: selectedCount,
                })
              : t("No reading sections selected")}
          </div>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => {
                setSelected([]);
                setError(null);
              }}
              className="rounded-xl border border-[var(--border)] px-4 py-2 text-sm font-medium text-[var(--muted-foreground)] transition-colors hover:bg-[var(--muted)] hover:text-[var(--foreground)]"
            >
              {t("Clear")}
            </button>
            <button
              type="button"
              onClick={() => {
                onApply(selected);
                onClose();
              }}
              className="rounded-xl bg-[var(--primary)] px-4 py-2 text-sm font-medium text-[var(--primary-foreground)] transition-opacity hover:opacity-90"
            >
              {t("Apply")}
            </button>
          </div>
        </div>
      </div>
    </PickerShell>
  );
}
