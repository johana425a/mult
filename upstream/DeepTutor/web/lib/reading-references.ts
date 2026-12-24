"use client";

import type { MaterialDetail, UnitKind } from "@/lib/reading-api";
import { unitPlace, unitPlaces } from "@/lib/reading-place";

// Both as in deeptutor/reading/references.py.
export const MAX_READING_REFERENCE_MATERIALS = 8;
export const MAX_READING_REFERENCE_UNITS = 100;

export interface SelectedReadingUnit {
  locator: number;
  title: string;
}

export interface SelectedReadingReference {
  materialId: string;
  revision: number;
  materialTitle: string;
  unit: UnitKind;
  units: SelectedReadingUnit[];
}

export interface ReadingReferencePayload {
  material_id: string;
  revision: number;
  locators: number[];
}

type Translate = (key: string, values?: Record<string, unknown>) => string;

/** One line to tick in the list of a material. */
export interface ReadingRow {
  key: string;
  title: string;
  place: string;
  /** How far below the top of the outline. */
  depth: number;
  units: SelectedReadingUnit[];
}

/** Every page or section of a material with its own title, if it has one. */
export function readingUnits(detail: MaterialDetail, t: Translate): SelectedReadingUnit[] {
  const titles = new Map<number, string>();
  for (const { locator, title } of [...detail.outline, ...detail.unit_refs])
    if (title.trim() && !titles.has(locator)) titles.set(locator, title.trim());
  return Array.from({ length: detail.unit_count }, (_, index) => ({
    locator: index + 1,
    title: titles.get(index + 1) ?? unitPlace(t, detail.unit, index + 1),
  }));
}

/**
 * What can be ticked: the chapters of a book that names them, with all their
 * pages, and otherwise each page or section.
 */
export function readingRows(detail: MaterialDetail, t: Translate): ReadingRow[] {
  const units = readingUnits(detail, t);
  const chapters = detail.outline.filter((row) => !row.synthesised && row.title.trim());
  if (detail.unit !== "page" || chapters.length < 2)
    return units.map((unit) => ({
      key: `${unit.locator}`,
      title: unit.title,
      place: unitPlace(t, detail.unit, unit.locator),
      depth: 0,
      units: [unit],
    }));
  const top = Math.min(...chapters.map((row) => row.level));
  return chapters.map((row, index) => {
    const next = chapters.slice(index + 1).find((other) => other.level <= row.level);
    // A chapter begins on a page of its own; a section often ends on the page
    // where the next one begins.
    const end = next ? next.locator - (next.level === top ? 1 : 0) : detail.unit_count;
    const pages = units.slice(row.locator - 1, Math.max(row.locator, end));
    return {
      key: `${index}`,
      title: row.title.trim(),
      place: unitPlaces(t, detail.unit, pages.map((page) => page.locator)),
      depth: row.level - top,
      units: pages,
    };
  });
}

export function selectedReadingsToPayload(
  references: SelectedReadingReference[],
): ReadingReferencePayload[] {
  return normalizeReadingReferences(
    references.map((reference) => ({
      material_id: reference.materialId,
      revision: reference.revision,
      locators: reference.units.map((unit) => unit.locator),
    })),
  );
}

export function countSelectedReadingUnits(
  references: SelectedReadingReference[],
): number {
  return references.reduce(
    (total, reference) => total + reference.units.length,
    0,
  );
}

export function normalizeReadingReferences(
  value: unknown,
): ReadingReferencePayload[] {
  if (!Array.isArray(value)) return [];
  const byReference = new Map<string, ReadingReferencePayload>();
  const materialIds = new Set<string>();
  let total = 0;

  for (const item of value) {
    if (!item || typeof item !== "object") continue;
    const record = item as Record<string, unknown>;
    const materialId =
      typeof record.material_id === "string"
        ? record.material_id.trim().toLowerCase()
        : "";
    // Same id shape the store accepts: content hashes and catalog rm_ ids.
    if (!/^(?:[0-9a-f]{8,64}|rm_[0-9a-f]{12})$/.test(materialId)) continue;
    const revision = record.revision;
    if (
      typeof revision !== "number" ||
      !Number.isSafeInteger(revision) ||
      revision <= 0
    ) {
      continue;
    }
    if (!Array.isArray(record.locators)) continue;
    const key = `${materialId}:${revision}`;
    let reference = byReference.get(key);
    if (
      !reference &&
      !materialIds.has(materialId) &&
      materialIds.size >= MAX_READING_REFERENCE_MATERIALS
    ) {
      continue;
    }
    for (const raw of record.locators) {
      if (
        typeof raw !== "number" ||
        !Number.isSafeInteger(raw) ||
        raw <= 0 ||
        reference?.locators.includes(raw)
      ) {
        continue;
      }
      if (total >= MAX_READING_REFERENCE_UNITS) break;
      if (!reference) {
        reference = { material_id: materialId, revision, locators: [] };
        byReference.set(key, reference);
        materialIds.add(materialId);
      }
      reference.locators.push(raw);
      total += 1;
    }
  }

  return [...byReference.values()].filter(
    (reference) => reference.locators.length > 0,
  );
}
