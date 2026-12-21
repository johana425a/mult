"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import {
  deleteAnnotation as deleteAnnotationApi,
  getMaterial,
  listAnnotations,
  saveAnnotation,
  type AnnotationDraft,
  type AnnotationItem,
  type MaterialDetail,
  type MaterialInfo,
} from "@/lib/reading-api";
import {
  setReadingMaterial,
  setReadingViewport,
} from "@/lib/reading-turn-state";
import {
  acceptsRefreshedMaterial,
  annotationSnapshot,
  mayReplaceAnnotations,
  type AnnotationWrites,
} from "@/lib/reading-refresh";

/**
 * The open document and its annotations, owned above the chat page.
 *
 * This provider lives in the workspace layout, NOT inside the chat page, and
 * that placement is the whole point: sending the first message of a session
 * changes the URL from `/chat` to `/chat/<id>`, which remounts the page
 * component. State held inside the reader pane died with it, so the document
 * vanished the moment the user asked their first question. The layout persists
 * across that navigation — which is exactly why the chat runtime sits there
 * too.
 *
 * The viewport (scroll position, selection) is deliberately NOT state: it
 * changes on every scroll tick and nothing renders from it, so it goes straight
 * into the module cell in `reading-turn-state` and is read once when a turn is
 * sent. Keeping it out of here is what stops scrolling the PDF from re-rendering
 * the message list.
 */
/**
 * A background refresh of the material that is already open, for example
 * after Bilibili subtitles were imported. It never starts navigation and
 * never touches the loading or error state. It applies only while the same
 * material is still open, `isCurrent()` holds and the signal is not aborted,
 * and it never replaces annotations the learner changed meanwhile.
 */
export interface ReadingRefreshOptions {
  refreshSignal: AbortSignal;
  isCurrent: () => boolean;
}

export interface ReadingContextValue {
  material: MaterialDetail | null;
  annotations: AnnotationItem[];
  loading: boolean;
  /** Last failure worth showing the user; cleared by `dismissError`. */
  error: string | null;
  openMaterial: (
    candidate: MaterialDetail | MaterialInfo | string,
    options?: ReadingRefreshOptions,
  ) => Promise<boolean>;
  closeMaterial: () => void;
  /** Insert or update an annotation, optimistically. */
  saveMark: (
    draft: AnnotationDraft,
    optimistic: AnnotationItem,
  ) => Promise<boolean>;
  /** Remove an annotation, optimistically. */
  removeMark: (annotation: AnnotationItem) => Promise<void>;
  /** Accept a mark the assistant just made (arrives via a tool result). */
  mergeMark: (annotation: AnnotationItem) => void;
  dismissError: () => void;
  setError: (message: string) => void;
  /** Report scroll position / selection. Does not trigger a render. */
  reportViewport: (next: {
    locator?: number;
    selection?: string;
    timeSeconds?: number | null;
  }) => void;
}

const noop = () => {};

const ReadingContext = createContext<ReadingContextValue>({
  material: null,
  annotations: [],
  loading: false,
  error: null,
  openMaterial: async () => false,
  closeMaterial: noop,
  saveMark: async () => false,
  removeMark: async () => {},
  mergeMark: noop,
  dismissError: noop,
  setError: noop,
  reportViewport: noop,
});

export function ReadingProvider({ children }: { children: ReactNode }) {
  const [material, setMaterial] = useState<MaterialDetail | null>(null);
  const [annotations, setAnnotations] = useState<AnnotationItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setErrorState] = useState<string | null>(null);
  // Guards against a slow open landing after the user opened something else.
  const openTokenRef = useRef(0);
  useEffect(() => () => { openTokenRef.current += 1; }, []);
  // The material a background refresh may replace: none while an open is loading.
  const refreshTarget = useRef<MaterialDetail | null>(null);
  refreshTarget.current = loading ? null : material;
  const refreshSequence = useRef(0);
  // Annotation writes since the current material opened. A refresh that
  // started while a write was pending, or saw one dispatched, keeps the marks.
  const markChanges = useRef<AnnotationWrites>({ version: 0, pending: 0 });

  // Mirror the open document into the turn-state cell, which is what the chat
  // reads when it sends. One effect rather than writes scattered through the
  // mutators, so the two can never disagree.
  useEffect(() => {
    setReadingMaterial(
      material?.material_id ?? null,
      material?.revision ?? null,
    );
  }, [material]);

  const refreshMaterial = useCallback(
    async (materialId: string, options: ReadingRefreshOptions) => {
      const generation = openTokenRef.current;
      const active = () => generation === openTokenRef.current
        && refreshTarget.current?.material_id === materialId
        && !options.refreshSignal.aborted && options.isCurrent();
      if (!active()) return false;
      const sequence = ++refreshSequence.current;
      const live = () => sequence === refreshSequence.current && active();
      const changes = markChanges.current;
      const snapshot = annotationSnapshot(changes);
      try {
        const next = await getMaterial(materialId, { signal: options.refreshSignal });
        // Never step back to an older revision than the one on screen.
        const valid = () => live()
          && acceptsRefreshedMaterial(next, materialId, refreshTarget.current?.revision);
        if (!valid()) return false;
        const marks = await listAnnotations(materialId, { signal: options.refreshSignal });
        if (!valid()) return false;
        // React may batch both updates. Advance the revision before another read.
        refreshTarget.current = next;
        setMaterial(next);
        if (mayReplaceAnnotations(snapshot, changes)) setAnnotations(marks);
        return true;
      } catch {
        // A cancelled or failed background read leaves the open material as it was.
        return false;
      }
    },
    [],
  );

  const openMaterial = useCallback(
    async (candidate: MaterialDetail | MaterialInfo | string, options?: ReadingRefreshOptions) => {
      if (options?.refreshSignal) {
        return refreshMaterial(typeof candidate === "string" ? candidate : candidate.material_id, options);
      }
      refreshTarget.current = null;
      markChanges.current = { version: 0, pending: 0 };
      const token = ++openTokenRef.current;
      setLoading(true);
      setErrorState(null);
      try {
        const detail =
          typeof candidate === "string"
            ? await getMaterial(candidate)
            : "outline" in candidate
              ? (candidate as MaterialDetail)
              : await getMaterial(candidate.material_id);
        if (token !== openTokenRef.current) return false;
        const marks = await listAnnotations(detail.material_id);
        if (token !== openTokenRef.current) return false;
        setMaterial(detail);
        setAnnotations(marks);
        return true;
      } catch (caught) {
        if (token !== openTokenRef.current) return false;
        setErrorState(
          caught instanceof Error
            ? caught.message
            : "This document could not be opened.",
        );
        return false;
      } finally {
        if (token === openTokenRef.current) setLoading(false);
      }
    },
    [refreshMaterial],
  );

  const closeMaterial = useCallback(() => {
    // Bump the token so an open still in flight cannot resurrect the document.
    openTokenRef.current += 1;
    refreshTarget.current = null;
    setMaterial(null);
    setAnnotations([]);
    setErrorState(null);
    setReadingViewport({ locator: 0, selection: "" });
  }, []);

  const saveMark = useCallback(
    async (draft: AnnotationDraft, optimistic: AnnotationItem) => {
      const materialId = material?.material_id;
      if (!materialId) return false;
      const writes = markChanges.current;
      writes.version++;
      writes.pending++;
      const token = openTokenRef.current;
      const previous = annotations.find(row => row.annotation_id === optimistic.annotation_id);
      setAnnotations(current => previous
        ? current.map(row => row.annotation_id === optimistic.annotation_id ? optimistic : row)
        : [...current, optimistic]);
      try {
        const saved = await saveAnnotation(materialId, draft);
        if (token === openTokenRef.current) setAnnotations(current => current.map(row => row.annotation_id === optimistic.annotation_id ? saved : row));
        return true;
      } catch (caught) {
        if (token !== openTokenRef.current) return false;
        setAnnotations(current => previous
          ? current.map(row => row.annotation_id === optimistic.annotation_id ? previous : row)
          : current.filter(row => row.annotation_id !== optimistic.annotation_id));
        setErrorState(caught instanceof Error ? caught.message : "That annotation could not be saved.");
        return false;
      } finally {
        writes.pending--;
      }
    }, [material, annotations],
  );

  const removeMark = useCallback(
    async (annotation: AnnotationItem) => {
      const materialId = material?.material_id;
      if (!materialId) return;
      const navigation = openTokenRef.current, writes = markChanges.current;
      const index = annotations.findIndex(row => row.annotation_id === annotation.annotation_id);
      writes.version++;
      writes.pending++;
      setAnnotations((current) => current.filter(
        (row) => row.annotation_id !== annotation.annotation_id,
      ));
      try {
        await deleteAnnotationApi(materialId, annotation.annotation_id);
      } catch {
        // Put this mark back where it was: pretending a failed delete
        // succeeded would lose it on the next reload. Restore only this mark,
        // and only while the same material is open, so a concurrent edit or
        // navigation is not undone.
        if (navigation !== openTokenRef.current) return;
        const restored = index >= 0 ? annotations[index] : null;
        if (restored) setAnnotations(current => current.some(row => row.annotation_id === annotation.annotation_id)
          ? current : [...current.slice(0, index), restored, ...current.slice(index)]);
        setErrorState("That annotation could not be removed.");
      } finally {
        writes.pending--;
      }
    },
    [material, annotations],
  );

  const mergeMark = useCallback((annotation: AnnotationItem) => {
    if (!annotation?.annotation_id) return;
    markChanges.current.version++;
    setAnnotations((current) => [
      ...current.filter(
        (row) => row.annotation_id !== annotation.annotation_id,
      ),
      annotation,
    ]);
  }, []);

  const reportViewport = useCallback(
    (next: {
      locator?: number;
      selection?: string;
      timeSeconds?: number | null;
    }) => setReadingViewport(next),
    [],
  );

  const dismissError = useCallback(() => setErrorState(null), []);
  const setError = useCallback((message: string) => setErrorState(message), []);

  const value = useMemo<ReadingContextValue>(
    () => ({
      material,
      annotations,
      loading,
      error,
      openMaterial,
      closeMaterial,
      saveMark,
      removeMark,
      mergeMark,
      dismissError,
      setError,
      reportViewport,
    }),
    [
      material,
      annotations,
      loading,
      error,
      openMaterial,
      closeMaterial,
      saveMark,
      removeMark,
      mergeMark,
      dismissError,
      setError,
      reportViewport,
    ],
  );

  return (
    <ReadingContext.Provider value={value}>{children}</ReadingContext.Provider>
  );
}

export function useReading(): ReadingContextValue {
  return useContext(ReadingContext);
}
