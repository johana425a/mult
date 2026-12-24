"use client";

import { useMemo, useState, type DragEvent } from "react";

/**
 * Makes an area take dropped files. `dragging` is true while files are held
 * over it. Text that is dragged is left to the browser. Areas may lie inside
 * each other: the inner one takes the files. Give a stable `take` where the
 * area is handed to a memoized component.
 *
 * A picture of a page counts as a file for the browser, also one of this very
 * page. An area where pictures stand sets `picturesOfPages` to false, or a
 * slip of the mouse on a picture would add it.
 */
export function useFileDrop(take: (files: File[]) => void, { picturesOfPages = true } = {}) {
  const [dragging, setDragging] = useState(false);
  const area = useMemo(() => {
    const isFor = (event: DragEvent) => {
      const types = Array.from(event.dataTransfer.types ?? []);
      return (
        !event.defaultPrevented &&
        (types.includes("Files") || event.dataTransfer.files?.length > 0) &&
        (picturesOfPages || !types.includes("text/html"))
      );
    };
    return {
      onDragOver: (event: DragEvent) => {
        if (!isFor(event)) return;
        event.preventDefault();
        setDragging(true);
      },
      onDragLeave: (event: DragEvent) => {
        if (!event.currentTarget.contains(event.relatedTarget as Node)) setDragging(false);
      },
      onDrop: (event: DragEvent) => {
        setDragging(false);
        if (!isFor(event)) return;
        event.preventDefault();
        const files = Array.from(event.dataTransfer.files);
        if (files.length) take(files);
      },
    };
  }, [picturesOfPages, take]);
  return { dragging, area };
}
