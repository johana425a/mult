"use client";

import {
  ArrowDown,
  ArrowUp,
  Blocks,
  ChevronDown,
  Plus,
  Trash2,
  CheckCircle2,
  Clock3,
  FileText,
  Layers,
  Loader2,
} from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { bookApi, type EstimateBasis } from "@/lib/book-api";
import type {
  BookDepth,
  Chapter,
  ContentType,
  PageNote,
  SourcePlace,
  Spine,
} from "@/lib/book-types";
import type { ChapterLength } from "@/lib/chapter-length";
import { unitOf } from "@/lib/reading-place";
import LinesTextarea from "@/shared/ui/LinesTextarea";
import Tooltip from "@/shared/ui/Tooltip";
import { PlacesOfBook, WrittenFrom } from "./WrittenFrom";

/**
 * Each chapter declares a *content type* — a hint to the SectionArchitect
 * about what kind of block sequence to plan (e.g. theory chapters get
 * Section + Figure + Quiz; practice chapters get more Quiz + Code).
 *
 * `overview` is intentionally excluded — it's reserved for the engine-injected
 * first chapter (the table of contents + concept map).
 */
interface ContentTypeOption {
  value: ContentType;
  label: string;
  description: string;
}

/**
 * The one block type the reader cannot switch off.
 *
 * `section` carries the chapter's prose; a chapter without it is a chapter
 * with no text in it. The backend enforces this too — the picker just does
 * not offer it, rather than offering it and refusing.
 */
const ALWAYS_ON_TYPE = "section";

interface BlockTypeOption {
  value: string;
  planner_default: boolean;
}

function ScopeOption({
  active,
  label,
  onClick,
}: {
  active: boolean;
  label: string;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-pressed={active}
      className={`px-2.5 py-1.5 font-medium transition-colors ${
        active
          ? "bg-[var(--primary)]/12 text-[var(--foreground)]"
          : "text-[var(--muted-foreground)] hover:bg-[var(--muted)]/40 hover:text-[var(--foreground)]"
      }`}
    >
      {label}
    </button>
  );
}

/** A part of the materials, or a chapter, that the book leaves out for now. */
function Remainder({
  title,
  places,
  bookId,
  action,
  onUse,
}: {
  title: string;
  places: SourcePlace[];
  bookId: string;
  action: string;
  onUse: () => void;
}) {
  return (
    <li className="flex flex-wrap items-center gap-x-3 gap-y-1.5 py-2">
      <div className="min-w-0 flex-1 space-y-1.5">
        {title && (
          <p className="break-words text-xs text-[var(--foreground)]">{title}</p>
        )}
        {places.length > 0 && <PlacesOfBook bookId={bookId} places={places} />}
      </div>
      <button
        type="button"
        onClick={onUse}
        className="inline-flex shrink-0 items-center gap-1 text-xs font-medium text-[var(--primary)] hover:underline"
      >
        <Plus className="h-3.5 w-3.5" /> {action}
      </button>
    </li>
  );
}

const CONTENT_TYPE_OPTIONS: ContentTypeOption[] = [
  {
    value: "theory",
    label: "Theory",
    description: "Long-form explanation with diagrams + flash cards + a quiz.",
  },
  {
    value: "derivation",
    label: "Derivation",
    description:
      "Step-by-step derivation, often with animation + verifying code.",
  },
  {
    value: "history",
    label: "Historical account",
    description: "Narrative + timeline + period image, ends with a recap quiz.",
  },
  {
    value: "practice",
    label: "Practice",
    description:
      "Quiz-heavy chapter with a runnable code scaffold + explanation.",
  },
  {
    value: "concept",
    label: "Concept",
    description: "Definition + figure + flash cards + common-pitfall callout.",
  },
];

function newChapter(title: string, places: SourcePlace[]): Chapter {
  return {
    id: `ch_new_${Date.now().toString(36)}`,
    title,
    learning_objectives: [],
    content_type: "theory",
    source_anchors: [],
    prerequisites: [],
    page_ids: [],
    summary: "",
    order: 0,
    places,
  };
}

/** Where a chapter from *place* belongs: behind the one with the pages before it. */
function seatFor(place: SourcePlace, chapters: Chapter[]): number {
  const unit = unitOf(place);
  const units = chapters.map((chapter) =>
    (chapter.places ?? [])
      .filter(({ material }) => material === place.material)
      .map((other) => unitOf(other) ?? 0),
  );
  if (!unit || !units.some((there) => there.length)) return chapters.length;
  return units.findLastIndex((there) => there.some((other) => other < unit)) + 1;
}

export interface SpineEditorProps {
  spine: Spine;
  onConfirm: (
    spine: Spine,
    autoCompile: boolean,
    /** `null` when the picker never loaded — leave the book's choice alone. */
    blockTypes: string[] | null,
  ) => void | Promise<void>;
  loading?: boolean;
  /** Book depth, so the estimate matches what will actually be generated. */
  depth?: BookDepth;
  /** Decides whether the estimate counts characters or words. */
  language?: string;
  /** The length that the learner asked for in the proposal, in place of the depth's. */
  chapterLength?: ChapterLength | null;
  /** The book's current block-type choice, if it already has one. */
  initialBlockTypes?: string[];
}

export default function SpineEditor({
  spine,
  onConfirm,
  loading = false,
  depth = "standard",
  language,
  chapterLength,
  initialBlockTypes,
}: SpineEditorProps) {
  const { t } = useTranslation();
  // Engine-injected chapters (the overview, deep-dive sub-pages) are not part
  // of the structure the reader authors, so they stay out of the editor.
  const [chapters, setChapters] = useState<Chapter[]>(() =>
    spine.chapters.filter((c) => !c.auto_overview && !c.deep_dive),
  );
  /** The way back from a click on the bin. */
  const [removed, setRemoved] = useState<Chapter[]>([]);
  /** The chapter that was just added; its title is what comes next. */
  const [added, setAdded] = useState("");
  const notInBookRef = useRef<HTMLElement>(null);
  const known = [...chapters, ...removed];
  const knowsPages = known.some((c) => c.places?.length);
  const unused = (spine.left_out ?? []).filter(
    ({ place }) => !known.some((c) => c.places?.includes(place)),
  );
  const [autoCompile, setAutoCompile] = useState(true);
  /**
   * Which kinds of content the chapters may contain.
   *
   * `null` until the planner's own list arrives — the web app must not keep a
   * second copy of what the architect can plan, or the two drift and the
   * reader is offered a type that never appears (or denied one that does).
   */
  const [blockTypes, setBlockTypes] = useState<string[] | null>(null);
  const [typeCatalog, setTypeCatalog] = useState<BlockTypeOption[]>([]);
  const [typesOpen, setTypesOpen] = useState(false);
  const typesRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    let cancelled = false;
    bookApi
      .blockTypes()
      .then(({ block_types }) => {
        if (cancelled) return;
        const catalog = block_types.filter(
          (option) => option.value !== ALWAYS_ON_TYPE,
        );
        setTypeCatalog(catalog);
        setBlockTypes((current) => {
          if (current) return current;
          if (initialBlockTypes?.length) {
            return catalog
              .filter((option) => initialBlockTypes.includes(option.value))
              .map((option) => option.value);
          }
          // Everything the templates already use, which is what a book
          // generated today contains.
          return catalog
            .filter((option) => option.planner_default)
            .map((option) => option.value);
        });
      })
      .catch(() => {
        // Without the list the picker simply does not appear; confirming
        // sends no restriction, which is exactly today's behaviour.
      });
    return () => {
      cancelled = true;
    };
  }, [initialBlockTypes]);

  useEffect(() => {
    if (!typesOpen) return;
    const onPointerDown = (event: MouseEvent) => {
      if (!typesRef.current?.contains(event.target as Node)) {
        setTypesOpen(false);
      }
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") setTypesOpen(false);
    };
    document.addEventListener("mousedown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("mousedown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [typesOpen]);
  const [basis, setBasis] = useState<EstimateBasis | null>(null);
  const wanted = chapterLength?.join("-");

  useEffect(() => {
    let cancelled = false;
    void bookApi
      .estimateBasis(depth, language, wanted)
      .then((result) => {
        if (!cancelled) setBasis(result.basis);
      })
      .catch(() => {
        // An estimate is a courtesy; its absence must not block confirming.
      });
    return () => {
      cancelled = true;
    };
  }, [depth, language, wanted]);

  const estimate = useMemo(() => {
    if (!basis) return null;
    let words = 0;
    let seconds = 0;
    for (const chapter of chapters) {
      const cost = basis[chapter.content_type] || basis.theory;
      if (!cost) continue;
      words += cost.words;
      seconds += cost.seconds;
    }
    return {
      chapters: chapters.length,
      words,
      minutes: Math.ceil(seconds / 60),
    };
  }, [basis, chapters]);

  const updateChapter = (idx: number, patch: Partial<Chapter>) => {
    setChapters((prev) =>
      prev.map((c, i) => (i === idx ? { ...c, ...patch } : c)),
    );
  };

  const move = (idx: number, dir: -1 | 1) => {
    setChapters((prev) => {
      const next = [...prev];
      const target = idx + dir;
      if (target < 0 || target >= next.length) return prev;
      [next[idx], next[target]] = [next[target], next[idx]];
      return next.map((c, i) => ({ ...c, order: i }));
    });
  };

  const remove = (idx: number) => {
    setRemoved((prev) => [...prev, { ...chapters[idx], order: idx }]);
    setChapters((prev) =>
      prev.filter((_, i) => i !== idx).map((c, i) => ({ ...c, order: i })),
    );
  };

  const insert = (chapter: Chapter, at: number) => {
    setChapters((prev) =>
      [...prev.slice(0, at), chapter, ...prev.slice(at)].map((c, i) => ({ ...c, order: i })),
    );
  };

  const putBack = (chapter: Chapter) => {
    setRemoved((prev) => prev.filter((c) => c !== chapter));
    insert(chapter, chapter.order);
  };

  const addChapter = (from?: PageNote) => {
    const title = from?.title.replace(/…$/, "") || t("New chapter");
    const chapter = newChapter(title, from ? [from.place] : []);
    setAdded(chapter.id);
    insert(chapter, from ? seatFor(from.place, chapters) : chapters.length);
  };

  const handleConfirm = async () => {
    const edited = chapters.filter((c) => c.title.trim());
    // Re-attach what the editor hid, so confirming never silently deletes an
    // overview or a deep dive — but in their proper places: the overview leads
    // the book, deep dives trail it. Appending everything to the end left the
    // overview out of position and carrying a stale `order`.
    const overview = spine.chapters.filter((c) => c.auto_overview);
    const deepDives = spine.chapters.filter(
      (c) => c.deep_dive && !c.auto_overview,
    );
    const merged = [...overview, ...edited, ...deepDives].map((c, i) => ({
      ...c,
      order: i,
    }));
    // `section` is implied by the backend and is not the reader's to drop:
    // it is the chapter's prose.
    await onConfirm(
      { ...spine, chapters: merged },
      autoCompile,
      blockTypes ? [ALWAYS_ON_TYPE, ...blockTypes] : null,
    );
  };

  return (
    <div className="flex h-full flex-col">
      <header className="border-b border-[var(--border)] bg-[var(--card)]/60 px-6 py-4">
        <h2 className="text-lg font-semibold text-[var(--foreground)]">
          {t("Review the chapter spine")}
        </h2>
        <p className="mt-1 text-sm text-[var(--muted-foreground)]">
          {t(
            "Reorder, rename, or remove chapters before the book starts compiling.",
          )}
          {unused.length > 0 && (
            <button
              type="button"
              onClick={() => notInBookRef.current?.scrollIntoView({ block: "center" })}
              className="ml-2 underline decoration-dotted underline-offset-4 hover:text-[var(--foreground)]"
            >
              {t("Some pages of your materials are in no chapter.")}
            </button>
          )}
        </p>
      </header>

      <div className="flex-1 overflow-y-auto px-6 py-4">
        <div data-reorder="" className="mx-auto flex w-full max-w-3xl flex-col gap-3">
          {chapters.map((chapter, idx) => (
            <div
              key={chapter.id}
              data-anim="fold"
              className="rounded-2xl border border-[var(--border)] bg-[var(--card)] p-4 shadow-sm"
            >
              <div className="flex items-start justify-between gap-2">
                <input
                  value={chapter.title}
                  autoFocus={chapter.id === added}
                  aria-label={t("Chapter title")}
                  onChange={(e) =>
                    updateChapter(idx, { title: e.target.value })
                  }
                  className="flex-1 rounded-lg border border-transparent bg-transparent px-2 py-1 text-base font-semibold text-[var(--foreground)] outline-none focus:border-[var(--border)]"
                />
                <div className="flex items-center gap-1">
                  <button
                    onClick={() => move(idx, -1)}
                    aria-label={t("Move chapter up")}
                    disabled={idx === 0}
                    className="rounded-md border border-[var(--border)] p-1 text-[var(--muted-foreground)] disabled:opacity-30"
                  >
                    <ArrowUp className="h-3.5 w-3.5" />
                  </button>
                  <button
                    onClick={() => move(idx, 1)}
                    aria-label={t("Move chapter down")}
                    disabled={idx === chapters.length - 1}
                    className="rounded-md border border-[var(--border)] p-1 text-[var(--muted-foreground)] disabled:opacity-30"
                  >
                    <ArrowDown className="h-3.5 w-3.5" />
                  </button>
                  <button
                    onClick={() => remove(idx)}
                    aria-label={t("Remove chapter")}
                    className="rounded-md border border-rose-300/60 p-1 text-rose-500 hover:bg-rose-50 dark:hover:bg-rose-500/10"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                </div>
              </div>

              <div className="mt-3 grid gap-3 sm:grid-cols-2">
                <label className="text-xs text-[var(--muted-foreground)]">
                  <span className="flex items-center gap-1">
                    {t("Content type")}
                    <Tooltip
                      label={t(
                        "Hint that drives the chapter's block plan (text length, whether to include diagrams / quizzes / code, etc.).",
                      )}
                    >
                      <span
                        tabIndex={0}
                        role="note"
                        className="cursor-help text-[10px] opacity-60"
                      >
                        ⓘ
                      </span>
                    </Tooltip>
                  </span>
                  <select
                    value={chapter.content_type}
                    onChange={(e) =>
                      updateChapter(idx, {
                        content_type: e.target.value as ContentType,
                      })
                    }
                    className="mt-1 w-full rounded-md border border-[var(--border)] bg-[var(--background)] px-2 py-1.5 text-sm text-[var(--foreground)]"
                  >
                    {CONTENT_TYPE_OPTIONS.map((opt) => (
                      <option key={opt.value} value={opt.value}>
                        {t(opt.label)}
                      </option>
                    ))}
                  </select>
                  <span className="mt-1 block text-[11px] leading-snug text-[var(--muted-foreground)]/80">
                    {t(
                      CONTENT_TYPE_OPTIONS.find(
                        (o) => o.value === chapter.content_type,
                      )?.description ||
                        "Hint for the architect about what blocks to plan.",
                    )}
                  </span>
                </label>
                <label className="text-xs text-[var(--muted-foreground)]">
                  {t("Chapter summary")}
                  <textarea
                    value={chapter.summary}
                    onChange={(e) =>
                      updateChapter(idx, { summary: e.target.value })
                    }
                    rows={3}
                    placeholder={t("What it is about. Stands in the contents of the book")}
                    className="mt-1 w-full resize-none rounded-md border border-[var(--border)] bg-[var(--background)] px-2 py-1.5 text-sm text-[var(--foreground)]"
                  />
                </label>
              </div>

              <label className="mt-3 block text-xs text-[var(--muted-foreground)]">
                {t("Learning objectives (one per line)")}
                <LinesTextarea
                  value={chapter.learning_objectives}
                  onChange={(learning_objectives) =>
                    updateChapter(idx, { learning_objectives })
                  }
                  rows={3}
                  className="mt-1 w-full resize-none rounded-md border border-[var(--border)] bg-[var(--background)] px-2 py-1.5 text-sm text-[var(--foreground)]"
                />
              </label>

              <label className="mt-3 block text-xs text-[var(--muted-foreground)]">
                {t("Wishes for the writing")}
                <textarea
                  value={chapter.author_notes ?? ""}
                  onChange={(e) =>
                    updateChapter(idx, { author_notes: e.target.value })
                  }
                  rows={2}
                  placeholder={t("Length, style, exercises. Not printed in the book")}
                  className="mt-1 w-full resize-none rounded-md border border-[var(--border)] bg-[var(--background)] px-2 py-1.5 text-sm text-[var(--foreground)]"
                />
              </label>

              {knowsPages && (
                <div className="mt-3">
                  {chapter.places?.length ? (
                    <WrittenFrom bookId={spine.book_id} places={chapter.places} />
                  ) : (
                    <p className="text-xs text-[var(--muted-foreground)]">
                      {t(
                        "It names no pages. When it is written, its title and objectives are looked up in your materials.",
                      )}
                    </p>
                  )}
                </div>
              )}
            </div>
          ))}

          {unused.length + removed.length > 0 && (
            <section
              ref={notInBookRef}
              data-anim="fold"
              aria-label={t("Not in the book")}
              className="rounded-2xl border border-dashed border-[var(--border)] bg-[var(--card)] p-4"
            >
              <h3 className="text-sm font-semibold text-[var(--foreground)]">
                {t("Not in the book")}
              </h3>
              {unused.length > 0 && (
                <p className="mt-1 text-xs text-[var(--muted-foreground)]">
                  {t(
                    "These pages of your materials are in no chapter. A cover, a table of contents or an index can stay here. If a topic is missing, make a chapter of its pages.",
                  )}
                </p>
              )}
              <ul className="mt-3 divide-y divide-[var(--border)]">
                {unused.map((note) => (
                  <Remainder
                    key={[note.place.material, ...note.place.first].join(" ")}
                    title={note.title}
                    places={[note.place]}
                    bookId={spine.book_id}
                    action={t("Make it a chapter")}
                    onUse={() => addChapter(note)}
                  />
                ))}
                {removed.map((chapter) => (
                  <Remainder
                    key={chapter.id}
                    title={chapter.title}
                    places={chapter.places ?? []}
                    bookId={spine.book_id}
                    action={t("Put it back")}
                    onUse={() => putBack(chapter)}
                  />
                ))}
              </ul>
            </section>
          )}

          <button
            onClick={() => addChapter()}
            className="inline-flex items-center justify-center gap-1.5 rounded-xl border border-dashed border-[var(--border)] bg-[var(--card)] px-3 py-2 text-sm font-medium text-[var(--muted-foreground)] hover:border-[var(--primary)]/40 hover:text-[var(--primary)]"
          >
            <Plus className="h-4 w-4" /> {t("Add chapter")}
          </button>
        </div>
      </div>

      <footer className="border-t border-[var(--border)] bg-[var(--card)]/60 px-6 py-3">
        <div className="mx-auto flex w-full max-w-3xl flex-wrap items-center justify-between gap-3">
          {/* Confirming here starts dozens of model calls. Say so first. */}
          <div className="flex items-center gap-3 text-[11px] text-[var(--muted-foreground)]">
            <span className="inline-flex items-center gap-1">
              <Layers className="h-3 w-3" />
              {t("{{count}} chapters", { count: chapters.length })}
            </span>
            {estimate && estimate.words > 0 && (
              <>
                <span className="inline-flex items-center gap-1">
                  <FileText className="h-3 w-3" />
                  {t("~{{count}} words", {
                    count: Math.round(estimate.words / 100) * 100,
                  })}
                </span>
                <span className="inline-flex items-center gap-1">
                  <Clock3 className="h-3 w-3" />
                  {t("~{{count}} min to generate", { count: estimate.minutes })}
                </span>
              </>
            )}
          </div>

          {/* Anchor the picker to the whole action row. Its button can be
              narrower than the menu and sit at the editor's left edge. */}
          <div className="relative flex min-w-0 max-w-full flex-wrap items-center gap-2">
            {/* #655: the backend always supported deferring compilation; only
                the UI insisted on building everything up front. */}
            {/* What goes *in* a chapter, beside how many chapters. Both
                answer "what will be generated", and each block type is a
                model call per chapter — so leaving a kind out is how a
                reader controls both the shape and the cost of the book. */}
            {blockTypes && typeCatalog.length > 0 && (
              <div className="min-w-0 max-w-full" ref={typesRef}>
                <button
                  type="button"
                  onClick={() => setTypesOpen((current) => !current)}
                  aria-expanded={typesOpen}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-[var(--border)] px-2.5 py-[7px] text-[11px] font-medium text-[var(--muted-foreground)] transition-colors hover:border-[var(--primary)]/40 hover:text-[var(--foreground)]"
                >
                  <Blocks className="h-3 w-3" />
                  {blockTypes.length === typeCatalog.length
                    ? t("All content types")
                    : t("{{count}} content types", {
                        count: blockTypes.length + 1,
                      })}
                  <ChevronDown
                    className={`h-3 w-3 transition-transform ${
                      typesOpen ? "rotate-180" : ""
                    }`}
                  />
                </button>
                {typesOpen && (
                  <div
                    data-anim="pop"
                    className="absolute bottom-full start-0 z-40 mb-1.5 flex max-h-[55dvh] w-64 max-w-full flex-col overflow-y-auto rounded-xl border border-[var(--border)] bg-[var(--card)] p-2 shadow-lg"
                  >
                    <p className="px-1.5 pb-1.5 text-[11px] leading-snug text-[var(--muted-foreground)]">
                      {t(
                        "Kinds of content the chapters may contain. Each one is a separate model call per chapter.",
                      )}
                    </p>
                    <ul className="min-h-16 max-h-64 overflow-y-auto">
                      <li className="flex items-center gap-2 rounded-md px-1.5 py-1 text-[12px] text-[var(--muted-foreground)]">
                        <input
                          type="checkbox"
                          checked
                          disabled
                          className="h-3.5 w-3.5 shrink-0 accent-[var(--primary)]"
                        />
                        <span className="text-[var(--foreground)]">
                          {t(ALWAYS_ON_TYPE)}
                        </span>
                        <span className="ml-auto text-[10.5px] opacity-70">
                          {t("always")}
                        </span>
                      </li>
                      {typeCatalog.map((option) => {
                        const on = blockTypes.includes(option.value);
                        return (
                          <li key={option.value}>
                            <label className="flex cursor-pointer items-center gap-2 rounded-md px-1.5 py-1 text-[12px] hover:bg-[var(--muted)]">
                              <input
                                type="checkbox"
                                checked={on}
                                onChange={() =>
                                  setBlockTypes((current) =>
                                    (current || []).includes(option.value)
                                      ? (current || []).filter(
                                          (value) => value !== option.value,
                                        )
                                      : [...(current || []), option.value],
                                  )
                                }
                                className="h-3.5 w-3.5 shrink-0 accent-[var(--primary)]"
                              />
                              <span className="min-w-0 break-words text-[var(--foreground)]">
                                {t(option.value)}
                              </span>
                            </label>
                          </li>
                        );
                      })}
                    </ul>
                    <div className="mt-1 flex items-center justify-between border-t border-[var(--border)] pt-1.5">
                      <button
                        type="button"
                        onClick={() =>
                          setBlockTypes(
                            typeCatalog.map((option) => option.value),
                          )
                        }
                        className="rounded-md px-1.5 py-1 text-[11px] text-[var(--muted-foreground)] hover:text-[var(--foreground)]"
                      >
                        {t("Select all")}
                      </button>
                      <button
                        type="button"
                        onClick={() =>
                          setBlockTypes(
                            typeCatalog
                              .filter((option) => option.planner_default)
                              .map((option) => option.value),
                          )
                        }
                        className="rounded-md px-1.5 py-1 text-[11px] text-[var(--muted-foreground)] hover:text-[var(--foreground)]"
                      >
                        {t("Reset to default")}
                      </button>
                    </div>
                  </div>
                )}
              </div>
            )}
            <div className="inline-flex overflow-hidden rounded-lg border border-[var(--border)] text-[11px]">
              <ScopeOption
                active={autoCompile}
                label={t("Generate all chapters")}
                onClick={() => setAutoCompile(true)}
              />
              <ScopeOption
                active={!autoCompile}
                label={t("Each chapter when I open it")}
                onClick={() => setAutoCompile(false)}
              />
            </div>
            {/* One label for both scopes. Swapping it between "Confirm spine
                & start compiling" and "Confirm spine" resized the button and
                shoved the scope control sideways, so picking a scope moved
                the thing you had just picked. */}
            <button
              onClick={handleConfirm}
              // A book without chapters would be an overview of nothing.
              disabled={loading || !chapters.some((c) => c.title.trim())}
              className="inline-flex items-center gap-2 rounded-lg bg-[var(--primary)] px-4 py-2 text-sm font-medium text-[var(--primary-foreground)] hover:opacity-90 disabled:opacity-50"
            >
              {loading ? (
                <Loader2 className="h-4 w-4 animate-spin" />
              ) : (
                <CheckCircle2 className="h-4 w-4" />
              )}
              {t("Confirm spine")}
            </button>
          </div>
        </div>
        {/* Always rendered, one line high, so the scope control does not sit
            on a footer that grows and shrinks under it. Each scope says what
            it costs — that is the whole reason to offer the choice. */}
        <p className="mx-auto mt-2 min-h-[1.25rem] w-full max-w-3xl text-[11px] leading-5 text-[var(--muted-foreground)]">
          {autoCompile
            ? t(
                "Every chapter is written now, in order. You can read the first one while the rest are still coming.",
              )
            : t(
                "Chapters will be generated the first time you open them — useful when you want to read as you go, or keep an eye on model usage.",
              )}
        </p>
      </footer>
    </div>
  );
}
