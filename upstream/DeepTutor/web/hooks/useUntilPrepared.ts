"use client";

import { useEffect } from "react";

interface ReadingRow {
  material_id: string;
  status: string;
}

/**
 * Loads a list again for as long as something in it is being prepared, so that
 * no page shows a spinner that has long since finished.
 *
 * The waits grow. A flat few seconds forever means a source wedged in
 * "processing" quietly hammers the API for as long as the page stays open. Each
 * finished or added source starts the pace anew.
 */
export function useUntilPrepared(materials: readonly ReadingRow[], load: () => Promise<unknown>) {
  const waitingFor = materials
    .filter(({ status }) => status === "processing" || status === "queued")
    .map(({ material_id }) => material_id)
    .join(" ");
  useEffect(() => {
    if (!waitingFor) return;
    let attempt = 0;
    let timer = 0;
    let stopped = false;
    const wait = () => {
      if (stopped) return;
      timer = window.setTimeout(() => {
        attempt += 1;
        // A failed look is not news: the next one follows.
        void load().catch(() => {}).finally(wait);
      }, Math.min(2500 * 2 ** Math.floor(attempt / 4), 30_000));
    };
    wait();
    return () => {
      stopped = true;
      window.clearTimeout(timer);
    };
  }, [load, waitingFor]);
}
