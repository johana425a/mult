"use client";

import { calmActionError } from "@/lib/learner-copy";
import { LearnerFacingError } from "@/lib/learner-failure";
import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { Loader2 } from "lucide-react";
import { useTranslation } from "react-i18next";
import { loadPdfjs, pdfjsAssetUrls, type PdfDocument } from "@/lib/pdfjs-loader";
import type {
  AnnotationItem,
  NormalisedRect,
  ReadingTextSelector,
} from "@/lib/reading-api";
import { renderMaterialUrl } from "@/lib/reading-api";
import { FIT_WIDTH, loadPdfZoom, nextPdfZoom, savePdfZoom } from "@/lib/pdf-zoom";
import { readerDisplayShortcut } from "@/lib/reading-display-preferences";
import { domRangeForQuote } from "@/lib/reading-quote-locator";
import {
  cleanQuote,
  selectionTextWithoutLineNumbers,
  locatorOfSelection,
  normaliseRects,
} from "@/lib/reading-selection";
import { PdfPage } from "./PdfPage";
import { PdfZoomControls } from "./PdfZoomControls";

/** Pages kept rendered on each side of the viewport. */
const RENDER_MARGIN = 1;
/** How long a `reader_goto` highlight pulses before fading. */
const PAGE_GAP = 16;
/** Wheel travel, with Ctrl held, that makes one zoom step. */
const WHEEL_STEP = 60;

export interface SelectionPayload {
  locator: number;
  quote: string;
  /**
   * The quote as reading text, when the page put something that is not text
   * into it (margin line numbers). Questions carry this; marks keep `quote`.
   */
  text?: string;
  rects: NormalisedRect[];
  sourceAnchor?: string;
  selectors?: ReadingTextSelector[];
  /** Viewport coordinates of the selection, for popover placement. */
  anchor: { x: number; y: number };
}

export interface JumpRequest {
  locator: number;
  quote?: string;
  /** Changes on every request so repeats of the same target still fire. */
  nonce: number;
}

export interface PdfDocumentViewProps {
  materialId: string;
  unitCount: number;
  annotations: AnnotationItem[];
  jump: JumpRequest | null;
  highlightedAnnotationId?: string | null;
  onSelection: (payload: SelectionPayload | null) => void;
  onAnnotationClick?: (annotation: AnnotationItem) => void;
  onVisibleLocatorChange?: (locator: number) => void;
}

/**
 * Scrolling PDF view with windowed rendering.
 *
 * Every page is laid out at its real height from the start (measured from page
 * one and refined as pages render), so the scrollbar is honest and jumping to a
 * locator lands in the right place without rendering the pages in between. Only
 * pages near the viewport hold a canvas — a 600-page book would otherwise
 * exhaust canvas memory long before the user reached the end.
 */
export function PdfDocumentView({
  materialId,
  unitCount,
  annotations,
  jump,
  highlightedAnnotationId,
  onSelection,
  onAnnotationClick,
  onVisibleLocatorChange,
}: PdfDocumentViewProps) {
  const { t } = useTranslation();
  const scrollRef = useRef<HTMLDivElement | null>(null);
  // Loaded document and load error are both tagged with the material they
  // belong to, so switching documents invalidates them by derivation instead of
  // by a synchronous reset inside the effect (which would cascade a render).
  const [loaded, setLoaded] = useState<{
    materialId: string;
    doc: PdfDocument;
    ratio: number;
  } | null>(null);
  const [loadError, setLoadError] = useState<{
    materialId: string;
    message: string;
  } | null>(null);
  const [loadAttempt, setLoadAttempt] = useState(0);
  const [fitWidth, setFitWidth] = useState(0);
  const [zoom, setZoom] = useState(loadPdfZoom);
  const zoomRef = useRef(zoom);
  const pageWidth = Math.round(fitWidth * zoom);
  const committedWidthRef = useRef(0);
  const resizeAnchorRef = useRef<{
    doc: PdfDocument;
    locator: string;
    fraction: number;
    viewportOffset: number;
    /** The same sideways: `x` px into the view lies this share of the width. */
    x: number;
    column: number;
  } | null>(null);
  const [visibleLocator, setVisibleLocator] = useState(1);
  // Tagged with the jump's nonce for the same reason: a stale flash cannot
  // outlive the request that produced it.
  const [flash, setFlash] = useState<{
    nonce: number;
    locator: number;
    rects: NormalisedRect[];
  } | null>(null);

  const doc = loaded?.materialId === materialId ? loaded.doc : null;
  const fallbackRatio =
    loaded?.materialId === materialId ? loaded.ratio : 1.414; // A4 until measured
  const error = loadError?.materialId === materialId ? loadError.message : null;

  // -- document ------------------------------------------------------------

  useEffect(() => {
    let cancelled = false;
    // The loading task — not the document proxy — owns `destroy()`, and
    // destroying it is what releases the worker port and the buffered file.
    let task: { destroy: () => Promise<void> } | null = null;
    let loadTimer: ReturnType<typeof setTimeout> | undefined;

    (async () => {
      try {
        const pdfjs = await loadPdfjs();
        if (cancelled) return;
        const loadingTask = pdfjs.getDocument({
          // The reading store keeps original bytes separately. Its browser
          // view repairs broken container xrefs without rewriting page content.
          // Feeding the raw file bypasses that repair and can force PDF.js to
          // allocate a whole-file string beyond the browser's limit.
          url: renderMaterialUrl(materialId),
          // Image decoders, character tables and fonts that the file relies on
          // without containing them.
          ...pdfjsAssetUrls(),
          // The render route sits behind the session cookie like every other API
          // route; pdf.js does its own fetching, so it needs telling.
          withCredentials: true,
          // The backend supports byte ranges. Read the xref/current pages on
          // demand instead of buffering a whole large textbook in every tab.
          disableStream: true,
          disableAutoFetch: true,
          // Large flat page trees otherwise fan out thousands of 64 KiB
          // requests and exhaust Chromium's pending-request resources.
          rangeChunkSize: 1024 * 1024,
        });
        task = loadingTask;
        const deadline = new Promise<never>((_, reject) => {
          loadTimer = setTimeout(() => {
            reject(new LearnerFacingError(t("Opening the document timed out. Retry to continue.")));
            void loadingTask.destroy().catch(() => {});
          }, 90_000);
        });
        const opened: PdfDocument = await Promise.race([loadingTask.promise, deadline]);
        if (cancelled) return;
        const first = await Promise.race([opened.getPage(1), deadline]);
        const viewport = first.getViewport({ scale: 1 });
        if (cancelled) return;
        setLoaded({
          materialId,
          doc: opened,
          ratio: viewport.width > 0 ? viewport.height / viewport.width : 1.414,
        });
      } catch (caught) {
        if (cancelled) return;
        setLoadError({
          materialId,
          message:
            calmActionError(caught, "open"),
        });
      } finally {
        clearTimeout(loadTimer);
      }
    })();

    return () => {
      cancelled = true;
      clearTimeout(loadTimer);
      // Release the worker's copy of the file; without this each opened
      // document leaks a worker port for the life of the session.
      void task?.destroy().catch(() => {});
    };
  }, [materialId, t, loadAttempt]);

  // -- width ---------------------------------------------------------------

  useLayoutEffect(() => {
    committedWidthRef.current = pageWidth;
    const anchor = resizeAnchorRef.current;
    resizeAnchorRef.current = null;
    const root = scrollRef.current;
    if (!root || !anchor || anchor.doc !== doc) return;
    const page = root.querySelector<HTMLElement>(
      `[data-reader-unit="${anchor.locator}"]`,
    );
    if (!page) return;
    const rect = page.getBoundingClientRect();
    // Restore after the new page heights commit, before paint or the visible
    // locator effect can report the page at the old pixel scroll position.
    root.scrollTop = Math.max(
      0,
      root.scrollTop +
        rect.top -
        root.getBoundingClientRect().top +
        anchor.fraction * rect.height -
        anchor.viewportOffset,
    );
    root.scrollLeft = anchor.column * root.scrollWidth - anchor.x;
  }, [doc, pageWidth, zoom]);

  /**
   * Remembers what lies at a point of the view, by default its top edge, so that
   * the next page width can put it back there. Kept in page coordinates, plus any
   * gap above that page; several changes before a render keep the first.
   */
  const keepPlace = useCallback(
    (point?: { x: number; y: number }) => {
      const root = scrollRef.current;
      if (!root || !doc || resizeAnchorRef.current) return;
      const { x, y } = point ?? { x: root.clientWidth / 2, y: 0 };
      const view = root.getBoundingClientRect();
      const line = view.top + y;
      for (const page of root.querySelectorAll<HTMLElement>("[data-reader-unit]")) {
        const rect = page.getBoundingClientRect();
        if (rect.height <= 0 || rect.bottom <= line) continue;
        if (rect.top >= view.bottom) break;
        resizeAnchorRef.current = {
          doc,
          locator: page.dataset.readerUnit!,
          fraction: Math.max(0, (line - rect.top) / rect.height),
          viewportOffset: y + Math.max(0, rect.top - line),
          x,
          column: (root.scrollLeft + x) / Math.max(1, root.scrollWidth),
        };
        break;
      }
    },
    [doc],
  );

  /**
   * To be called after every jump. One that falls between a change of the page
   * width and the render that applies it would be undone by that render, which
   * puts back the place from before. So the place to return to jumps as well.
   */
  const keepNewPlace = useCallback(() => {
    if (!resizeAnchorRef.current) return;
    resizeAnchorRef.current = null;
    keepPlace();
  }, [keepPlace]);

  useEffect(() => {
    const element = scrollRef.current;
    if (!element) return;
    const measure = () => {
      // Leave room for the scrollbar gutter and the page's own margin.
      const available = element.clientWidth - 48;
      const nextWidth = Math.max(240, Math.min(1100, available));
      if (Math.round(nextWidth * zoomRef.current) === committedWidthRef.current) {
        // A resize can return to the committed width before React renders.
        // Do not leave an unused anchor to override a later user scroll.
        resizeAnchorRef.current = null;
      } else {
        keepPlace();
      }
      setFitWidth(nextWidth);
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, [doc, keepPlace]);

  // -- zoom ----------------------------------------------------------------

  const changeZoom = useCallback(
    (next: number, point?: { x: number; y: number }) => {
      if (next === zoomRef.current) return;
      keepPlace(point);
      zoomRef.current = next;
      setZoom(next);
      savePdfZoom(next);
    },
    [keepPlace],
  );

  useEffect(() => {
    const root = scrollRef.current;
    if (!root) return;
    let travel = 0;
    // Also a pinch on a touchpad. Not React's `onWheel`: that listener is
    // passive and could not keep the window from zooming as well.
    const onWheel = (event: WheelEvent) => {
      if (!event.ctrlKey) return;
      event.preventDefault();
      travel += event.deltaY;
      if (Math.abs(travel) < WHEEL_STEP) return;
      const view = root.getBoundingClientRect();
      changeZoom(nextPdfZoom(zoomRef.current, travel < 0 ? 1 : -1), {
        x: event.clientX - view.left,
        y: event.clientY - view.top,
      });
      travel = 0;
    };
    const onKeyDown = (event: KeyboardEvent) => {
      const action = readerDisplayShortcut({
        key: event.key,
        modifier: event.metaKey || event.ctrlKey,
        readerHovered: root.matches(":hover"),
        readerFocused: root.contains(document.activeElement),
      });
      if (!action) return;
      event.preventDefault();
      changeZoom(
        action === "reset"
          ? FIT_WIDTH
          : nextPdfZoom(zoomRef.current, action === "increase" ? 1 : -1),
      );
    };
    root.addEventListener("wheel", onWheel, { passive: false });
    window.addEventListener("keydown", onKeyDown);
    return () => {
      root.removeEventListener("wheel", onWheel);
      window.removeEventListener("keydown", onKeyDown);
    };
  }, [changeZoom]);

  // -- which page is on screen --------------------------------------------

  /**
   * Track the page on screen from scroll position, measured directly.
   *
   * Deliberately not an `IntersectionObserver`. That was the first
   * implementation and it does not fire at all in some embedded browsers — which
   * silently froze the render window at page 1, so scrolling to page 10 showed a
   * blank placeholder forever. Rect maths on a throttled scroll event has no
   * such dependency, and "which page covers the most of the viewport" is a
   * question it answers directly.
   */
  useEffect(() => {
    const root = scrollRef.current;
    if (!root || !doc) return;

    let frame = 0;
    const measure = () => {
      frame = 0;
      const rootRect = root.getBoundingClientRect();
      const pages = root.querySelectorAll<HTMLElement>("[data-reader-unit]");
      let best: { locator: number; covered: number } | null = null;
      for (const page of pages) {
        const rect = page.getBoundingClientRect();
        const covered =
          Math.min(rect.bottom, rootRect.bottom) -
          Math.max(rect.top, rootRect.top);
        if (covered <= 0) continue;
        const locator = Number(page.dataset.readerUnit ?? "0");
        if (!locator) continue;
        if (!best || covered > best.covered) best = { locator, covered };
      }
      if (best)
        setVisibleLocator((current) =>
          current === best.locator ? current : best.locator,
        );
    };

    const onScroll = () => {
      // One measurement per frame: a fast flick fires scroll dozens of times and
      // each measurement walks every page element.
      if (!frame) frame = window.requestAnimationFrame(measure);
    };

    measure();
    root.addEventListener("scroll", onScroll, { passive: true });
    return () => {
      root.removeEventListener("scroll", onScroll);
      if (frame) window.cancelAnimationFrame(frame);
    };
  }, [doc, unitCount, pageWidth]);

  useEffect(() => {
    onVisibleLocatorChange?.(visibleLocator);
  }, [visibleLocator, onVisibleLocatorChange]);

  /**
   * Which pages hold a canvas: those near the viewport, plus those near an
   * outstanding jump target.
   *
   * The jump anchor matters — a jump to a distant page has to render it *before*
   * its text layer can be searched for the quote, and waiting for the smooth
   * scroll to bring it into view first would time the search out.
   */
  const isActive = useCallback(
    (locator: number) => {
      const near = (anchor: number) =>
        Math.abs(locator - anchor) <= RENDER_MARGIN;
      return near(visibleLocator) || (jump ? near(jump.locator) : false);
    },
    [visibleLocator, jump],
  );

  // -- jumping -------------------------------------------------------------

  const scrollToLocator = useCallback((locator: number) => {
    const root = scrollRef.current;
    if (!root) return false;
    const target = root.querySelector<HTMLElement>(
      `[data-reader-unit="${locator}"]`,
    );
    if (!target) return false;
    // Measured, not `offsetTop`: the nearest positioned ancestor is the reader
    // shell (it is absolutely positioned), not this scroll container, so
    // `offsetTop` is off by the header's height. Rect maths is independent of
    // the offset-parent chain and cannot drift when the chrome above changes.
    const top =
      target.getBoundingClientRect().top -
      root.getBoundingClientRect().top +
      root.scrollTop -
      PAGE_GAP;
    // Assigned, never animated. Programmatic smooth scrolling is silently a
    // no-op in some embedded browsers, and `scroll-behavior` in CSS would make
    // this assignment inherit that failure — a citation jump that does nothing
    // is far worse than one that does not glide.
    root.scrollTop = Math.max(0, top);
    keepNewPlace();
    return true;
  }, [keepNewPlace]);

  /** A page is often taller than the view, so its top is not yet the quote. */
  const showRange = useCallback((range: Range) => {
    const root = scrollRef.current;
    if (!root) return;
    const view = root.getBoundingClientRect();
    const quote = range.getBoundingClientRect();
    if (quote.top < view.top || quote.bottom > view.bottom) {
      root.scrollTop += quote.top - view.top - view.height / 3;
    }
    if (quote.left < view.left || quote.right > view.right) {
      root.scrollLeft += quote.left - view.left - PAGE_GAP;
    }
    keepNewPlace();
  }, [keepNewPlace]);

  useEffect(() => {
    if (!jump || !doc) return;
    const locator = Math.min(Math.max(1, jump.locator), unitCount);
    const nonce = jump.nonce;
    const quote = jump.quote;
    let cancelled = false;
    let timer: number | undefined;

    // Scrolling and searching both wait a frame: the jump may have just widened
    // the render window, and the target page needs to exist in the DOM first.
    let scrollTries = 0;
    const run = () => {
      if (cancelled) return;
      if (!scrollToLocator(locator)) {
        // The page div may not be in the DOM for a frame after a jump widens the
        // render window. Bounded, so a locator that never appears (a truncated
        // document, say) cannot spin forever.
        scrollTries += 1;
        if (scrollTries <= 20) timer = window.setTimeout(run, 120);
        return;
      }
      if (!quote) return;
      let attempts = 0;
      const findQuote = () => {
        if (cancelled) return;
        attempts += 1;
        const root = scrollRef.current;
        const page = root?.querySelector<HTMLElement>(
          `[data-reader-unit="${locator}"]`,
        );
        const layer = page?.querySelector<HTMLElement>(".textLayer");
        if (layer && layer.childElementCount > 0) {
          const range = domRangeForQuote(layer, quote);
          const box = page?.getBoundingClientRect();
          if (range && box) {
            const rects = normaliseRects([...range.getClientRects()], {
              left: box.left,
              top: box.top,
              width: box.width,
              height: box.height,
            });
            if (rects.length) {
              setFlash({ nonce, locator, rects });
              showRange(range);
              return;
            }
          }
        }
        // Keep trying on a miss rather than giving up: a text layer is populated
        // progressively, so "has some children" does not mean "has all of them"
        // — a quote spanning a not-yet-rendered span would be lost forever if
        // the first non-empty poll were treated as final. Bounded, so a quote
        // that genuinely is not on the page (an image caption, a scan) stops
        // polling; the page is still scrolled into view, which is the useful
        // part of the request.
        if (attempts < 25) timer = window.setTimeout(findQuote, 120);
      };
      timer = window.setTimeout(findQuote, 140);
    };
    timer = window.setTimeout(run, 0);

    return () => {
      cancelled = true;
      if (timer) window.clearTimeout(timer);
    };
  }, [jump, doc, unitCount, scrollToLocator, showRange]);

  // Tagged with the nonce that produced it, so the previous jump's highlight is
  // superseded by derivation — no timer, and no way for a stale highlight to
  // outlive the request behind it. The mark itself persists until then; see the
  // `dt-reader-flash` rules for why it does not fade out.
  const activeFlash =
    flash && jump && flash.nonce === jump.nonce ? flash : null;

  // -- selection -----------------------------------------------------------

  const handlePointerUp = useCallback(() => {
    const selection = window.getSelection();
    if (!selection || selection.isCollapsed || selection.rangeCount === 0) {
      onSelection(null);
      return;
    }
    const range = selection.getRangeAt(0);
    const root = scrollRef.current;
    if (!root || !root.contains(range.commonAncestorContainer)) {
      onSelection(null);
      return;
    }
    const quote = cleanQuote(selection.toString());
    if (!quote) {
      onSelection(null);
      return;
    }

    // Attribute the selection to the page it started on, and measure against
    // that page's box so the rects are in its own normalised space.
    const startElement =
      range.startContainer.nodeType === Node.ELEMENT_NODE
        ? (range.startContainer as HTMLElement)
        : range.startContainer.parentElement;
    const page = startElement?.closest<HTMLElement>("[data-reader-unit]");
    const locator = locatorOfSelection([
      Number(page?.dataset.readerUnit ?? "0") || null,
    ]);
    if (!page || !locator) {
      onSelection(null);
      return;
    }

    const box = page.getBoundingClientRect();
    const clientRects = [...range.getClientRects()];
    const rects = normaliseRects(clientRects, {
      left: box.left,
      top: box.top,
      width: box.width,
      height: box.height,
    });
    if (!rects.length) {
      onSelection(null);
      return;
    }
    const last = clientRects[clientRects.length - 1];
    const text = selectionTextWithoutLineNumbers(range);
    onSelection({
      locator,
      quote,
      ...(text ? { text } : {}),
      rects,
      anchor: { x: last.left + last.width / 2, y: last.top },
    });
  }, [onSelection]);

  // -- render --------------------------------------------------------------

  if (error) {
    return (
      <div className="flex h-full flex-col items-center justify-center gap-2 px-8 text-center">
        <p className="text-[13px] font-medium text-[var(--foreground)]">
          {t("This document could not be opened.")}
        </p>
        <p className="max-w-[420px] text-[12px] text-[var(--muted-foreground)]">
          {error}
        </p>
        <button type="button" className="rounded-lg bg-[var(--primary)] px-3 py-1.5 text-[12px] text-[var(--primary-foreground)]"
          onClick={() => { setLoadError(null); setLoadAttempt(value => value + 1); }}>
          {t("Retry")}
        </button>
      </div>
    );
  }

  return (
    <div className="relative h-full">
      <div
        ref={scrollRef}
        onMouseUp={handlePointerUp}
        // The desk the pages lie on. This was `bg-[var(--muted)]/40`, which
        // compiles to nothing here — a var() colour has no channels for the
        // `/NN` modifier to reach into, so the rule was dropped and the desk
        // rendered the same white as the paper on it. `--secondary` is the
        // token for exactly this: one step back from the page.
        className="dt-reader-scroll h-full overflow-auto overscroll-contain bg-[var(--secondary)] px-6 py-4"
      >
        {!doc ? (
          <div className="flex h-full items-center justify-center gap-2 text-[12px] text-[var(--muted-foreground)]">
            <Loader2 size={14} className="animate-spin" />
            {t("Opening document…")}
          </div>
        ) : (
          <div
            // As wide as the widest page: a wider child of a centred column
            // sticks out to the left as well, where no scrolling reaches.
            className="flex w-max min-w-full flex-col items-center"
            style={{ gap: PAGE_GAP }}
          >
            {Array.from({ length: unitCount }, (_, index) => index + 1).map(
              (locator) => (
                <PdfPage
                  key={locator}
                  doc={doc}
                  locator={locator}
                  width={pageWidth}
                  fallbackRatio={fallbackRatio}
                  active={isActive(locator)}
                  annotations={annotations}
                  highlightedAnnotationId={highlightedAnnotationId}
                  flashRects={
                    activeFlash?.locator === locator
                      ? activeFlash.rects
                      : undefined
                  }
                  onAnnotationClick={onAnnotationClick}
                />
              ),
            )}
          </div>
        )}
      </div>
      {doc && <PdfZoomControls zoom={zoom} onChange={changeZoom} />}
    </div>
  );
}
