"use client";

import { useState, type DragEvent } from "react";

/** Makes an area take dropped files. `dragging` is true while files are held over it. */
export function useFileDrop(take: (files: File[]) => void) {
  const [dragging, setDragging] = useState(false);
  const area = {
    onDragOver: (event: DragEvent) => {
      event.preventDefault();
      setDragging(true);
    },
    onDragLeave: (event: DragEvent) => {
      if (!event.currentTarget.contains(event.relatedTarget as Node)) setDragging(false);
    },
    onDrop: (event: DragEvent) => {
      event.preventDefault();
      setDragging(false);
      const files = Array.from(event.dataTransfer.files);
      if (files.length) take(files);
    },
  };
  return { dragging, area };
}
