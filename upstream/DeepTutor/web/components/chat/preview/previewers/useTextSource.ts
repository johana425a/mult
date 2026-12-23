"use client";

import { calmActionError } from "@/lib/learner-copy";
import { useEffect, useRef, useState } from "react";
import { apiFetch } from "@/lib/api";
import { requestPreview } from "./requestPreview";

const MAX_TEXT_BYTES = 8 * 1024 * 1024; // 8 MB — preview, not a download

export type TextSourceState =
  | { kind: "loading" }
  | { kind: "ready"; text: string }
  | { kind: "error"; message: string };

const fetchFile = (url: string, signal: AbortSignal) => apiFetch(url, { signal });

/** The text of a file, which a Chinese or Japanese Windows may have saved in its own encoding. */
async function textOf(response: Response, url: string, filename: string, signal: AbortSignal): Promise<string> {
  try {
    return new TextDecoder("utf-8", { fatal: true }).decode(await response.arrayBuffer());
  } catch (error) {
    if (signal.aborted) throw error;
    // The service reads the file for the assistant as well and knows such encodings.
    const read = await requestPreview("text", url, filename, signal);
    if (!read.ok) throw new Error(`HTTP ${read.status}`);
    return read.text();
  }
}

/**
 * Fetch the text content at *url* (HEAD-checked for size to avoid pulling
 * a 50 MB log into memory). Aborts on unmount.
 *
 * If *fallbackText* is provided and the URL is empty/missing, we render
 * that text instead of fetching. This handles the office-doc case where
 * the backend already extracted plain text. *load* gets the text of a file
 * that is none itself. *filename* tells the service what kind of file it reads.
 */
export function useTextSource(
  url: string | null,
  filename: string,
  fallbackText?: string,
  load: typeof fetchFile = fetchFile,
): TextSourceState {
  const [state, setState] = useState<TextSourceState>(() =>
    !url && fallbackText !== undefined
      ? { kind: "ready", text: fallbackText }
      : { kind: "loading" },
  );
  const reqIdRef = useRef(0);

  useEffect(() => {
    // Inline fallback (no URL): nothing to fetch.
    if (!url) {
      if (fallbackText !== undefined) {
        setState({ kind: "ready", text: fallbackText });
      } else {
        setState({
          kind: "error",
          message: "Preview source is not available.",
        });
      }
      return;
    }

    const reqId = ++reqIdRef.current;
    const controller = new AbortController();
    setState({ kind: "loading" });

    (async () => {
      try {
        const res = await load(url, controller.signal);
        if (!res.ok) {
          throw new Error(`HTTP ${res.status}`);
        }
        const lengthHeader = res.headers.get("content-length");
        if (lengthHeader && Number(lengthHeader) > MAX_TEXT_BYTES) {
          throw new Error(
            "File is too large to preview as text. Use the Download button.",
          );
        }
        const text = await textOf(res, url, filename, controller.signal);
        if (reqIdRef.current !== reqId) return; // superseded
        setState({ kind: "ready", text });
      } catch (err) {
        if (controller.signal.aborted) return;
        if (reqIdRef.current !== reqId) return;
        const message =
          calmActionError(err, "load");
        setState({ kind: "error", message });
      }
    })();

    return () => {
      controller.abort();
    };
  }, [url, filename, fallbackText, load]);

  return state;
}
