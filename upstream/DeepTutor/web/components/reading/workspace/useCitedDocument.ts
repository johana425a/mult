"use client";

import { useEffect } from "react";

import { saveReadingPosition } from "@/lib/reading-api";
import { citationTargetFromHref } from "@/lib/reading-citations";
import type {
  ReadingLibraryMaterial,
  ReadingWorkspace,
} from "@/lib/reading-workspace-api";

/**
 * Opens the document an answer cites while no document reader is on screen:
 * a video is playing, or the chosen document is not ready. The reader itself
 * follows citations as long as it is there.
 *
 * The reader opens a document at its saved place, so the cited page is saved
 * as that place first.
 */
export function useCitedDocument(
  workspace: ReadingWorkspace | null,
  activeId: string,
  switchMaterial: (material: ReadingLibraryMaterial) => Promise<void>,
) {
  const active = workspace?.tabs.find((tab) => tab.material.material_id === activeId)?.material;
  const readerIsOpen = active?.status === "ready" && active.source_kind !== "youtube" &&
    active.render_mode !== "video" && active.render_mode !== "audio";
  useEffect(() => {
    if (readerIsOpen || !workspace) return;
    const onClick = (event: MouseEvent) => {
      if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
      const anchor = (event.target as Element | null)?.closest?.("a[href]");
      const target = citationTargetFromHref(anchor?.getAttribute("href"));
      const cited = workspace.tabs.find((tab) => tab.material.material_id === target?.materialId)?.material;
      if (!target || !cited || cited.material_id === activeId) return;
      event.preventDefault();
      event.stopPropagation();
      void saveReadingPosition(cited.material_id, { locator: target.locator, source_anchor: "" })
        // Without the page the document itself is still worth opening.
        .catch(() => undefined)
        .then(() => switchMaterial(cited));
    };
    document.addEventListener("click", onClick, true);
    return () => document.removeEventListener("click", onClick, true);
  }, [activeId, readerIsOpen, switchMaterial, workspace]);
}
