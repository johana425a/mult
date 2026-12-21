/**
 * Rules for refreshing the open reading material in the background (for
 * example after Bilibili subtitles were imported). Kept free of React so they
 * can be tested on their own (tests/reading-refresh-source.test.mjs).
 */

/** A refreshed material replaces the open one only if it is the same material at the same or a newer revision. */
export function acceptsRefreshedMaterial(
  next: { material_id?: unknown; revision?: unknown } | null | undefined,
  materialId: string,
  currentRevision: number | null | undefined,
): boolean {
  return !!next && next.material_id === materialId
    && typeof next.revision === "number" && Number.isSafeInteger(next.revision)
    && next.revision >= (currentRevision ?? 1);
}

/**
 * Annotation writes since the open material loaded. A refresh may replace the
 * annotations only when no write was pending at its start and none was
 * dispatched while it ran.
 */
export interface AnnotationWrites { version: number; pending: number }

export function annotationSnapshot(writes: AnnotationWrites): number | null {
  return writes.pending ? null : writes.version;
}

export function mayReplaceAnnotations(snapshot: number | null, writes: AnnotationWrites): boolean {
  return snapshot !== null && snapshot === writes.version;
}
