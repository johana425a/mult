"use client";

import { useCallback, useEffect, useRef, useState } from "react";

/**
 * Shared lifecycle primitives for document requests. The workspace keeps its
 * presentation state, while this hook owns cancellation and stale-result gates.
 */
export function useDocumentLifecycle() {
  const isUnmountedRef = useRef(false);
  const revisionRef = useRef(0);
  const saveTail = useRef<Promise<void> | null>(null);
  const [isSavingDoc, setIsSavingDoc] = useState(false);

  useEffect(() => {
    isUnmountedRef.current = false;
    return () => {
      isUnmountedRef.current = true;
    };
  }, []);

  const nextRevision = useCallback(() => {
    revisionRef.current += 1;
    return revisionRef.current;
  }, []);

  const isCurrentRevision = useCallback(
    (revision: number) =>
      !isUnmountedRef.current && revisionRef.current === revision,
    [],
  );

  // A rename, a debounced edit and the final flush all share one server base.
  // Start the first write immediately, even when called from unmount cleanup.
  const enqueueSave = useCallback((write: () => Promise<void>) => {
    const previous = saveTail.current;
    if (!isUnmountedRef.current) setIsSavingDoc(true);
    const task = previous ? previous.then(write, write) : write();
    saveTail.current = task;
    const done = () => {
      if (saveTail.current !== task) return;
      saveTail.current = null;
      if (!isUnmountedRef.current) setIsSavingDoc(false);
    };
    void task.then(done, done);
  }, []);

  return { isCurrentRevision, isUnmountedRef, nextRevision, revisionRef, enqueueSave, isSavingDoc };
}
