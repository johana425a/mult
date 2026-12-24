"use client";

import { calmActionError } from "@/lib/learner-copy";
import dynamic from "next/dynamic";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  FileText,
  Hash,
  Loader2,
  Pencil,
  Save,
  UserRound,
  type LucideIcon,
} from "lucide-react";
import { useTranslation } from "react-i18next";

import { apiFetch, apiUrl } from "@/lib/api";
import { askConfirm } from "@/lib/ask-confirm";
import LoadFailed from "@/components/common/LoadFailed";
import MemoryRunPanel from "@/components/memory/MemoryRunPanel";
import {
  MEMORY_LAYERS,
  MemoryPageBar,
  SURFACE_NAV,
  type MemoryNavEntry,
} from "@/components/memory/memory-layers";
import {
  asMarkdownText,
  recordTitle,
} from "@/components/memory/memory-records";
import styles from "@/components/memory/MemoryPages.module.css";
import { useViewFade } from "@/shared/ui/useViewFade";

const MarkdownRenderer = dynamic(
  () => import("@/components/common/MarkdownRenderer"),
  {
    ssr: false,
  },
);

type Layer = "L2" | "L3";

// Each bullet ends with an HTML comment carrying the entry id
// (``<!--m_01HZK...-->``). The parser round-trips it but the rendered
// view should not show it as text — and we want clicking a same-doc
// m_xxx footnote to scroll the user back to the citing bullet. Convert
// the comment to an inline span with an ``id`` so:
//   * the rendered output is visually empty (zero-width span)
//   * ``#m_xxx`` hash navigation works within the doc
// Requires ``allowHtml`` on the markdown renderer (we set it below).
const _ENTRY_ANCHOR_RE = /\s*<!--\s*(m_[0-9A-HJKMNP-TV-Z]{26})\s*-->/g;

// Rewrite footnote definitions so the ref text becomes a markdown link.
//
// Four link targets, picked by (ref shape, current layer):
//   * ``surface:id``       → ``/memory/l1?ref=surface:id`` (L2 → L1 hop)
//   * ``m_<ULID>`` in L2   → ``#m_<ULID>`` (same-doc scroll; anchor
//     span above provides the target)
//   * ``m_<ULID>`` in L3   → ``/memory/resolve?id=m_<ULID>``
//     (legacy pre-pivot doc; resolver page redirects to the right L2)
//   * bare ``<surface>``   → ``/memory/l2/<surface>`` (L3 → L2 hop;
//     new design, L3 cites L2 files not L2 entries)
//
// The link reads as a place ("Notebook: open the record"), not as the id.
//
// The label regex is intentionally loose so this hits BOTH layouts —
// the new consolidated ``[^1]:`` and the legacy entry-keyed
// ``[^m_xxx]:`` — so docs that pre-date the merge step still get
// clickable footnotes until the next mode pass migrates them.
const _FOOTNOTE_DEF_LINKIFY_SURFACE_REF_RE =
  /^(\[\^[^\]]+\]:\s*)([a-z][a-z0-9_-]*):([A-Za-z0-9_-]+)\s*$/gm;
const _FOOTNOTE_DEF_LINKIFY_ENTRY_RE =
  /^(\[\^[^\]]+\]:\s*)(m_[0-9A-HJKMNP-TV-Z]{26})\s*$/gm;
// Bare surface name — keep tight (whitelist) so a typo can't accidentally
// turn into an L2 hub link.
const _SURFACE_LABELS = new Map<string, string>(
  SURFACE_NAV.map(({ key, label }) => [key, label]),
);
const _FOOTNOTE_DEF_LINKIFY_BARE_RE =
  /^(\[\^[^\]]+\]:\s*)([a-z][a-z0-9_-]*)\s*$/gm;

// The first line of a stored text is its English working title; the page
// already names it. A title the learner wrote stays.
const _STORED_TITLE_RE =
  /^\s*# (?:[a-z]+ memory|Recent summary|User profile|Knowledge scope)[ \t]*\r?\n/;

// The renderer draws its own line above the sources.
const _LINE_ABOVE_SOURCES_RE = /\r?\n-{3,}[ \t]*\r?\n+(?=\[\^[^\]]+\]:)/;

export function prepareDocForRender(
  md: string,
  layer: Layer,
  t: (key: string, values?: Record<string, unknown>) => string,
  recordTitles?: ReadonlyMap<string, string>,
): string {
  // Anchor injection MUST come before linkify so that ``m_xxx`` text on
  // a footnote-definition line is matched as a ref, not chewed up by the
  // anchor regex (which only matches inside HTML comments).
  const withAnchors = md
    .replace(_STORED_TITLE_RE, "")
    .replace(_LINE_ABOVE_SOURCES_RE, "\n\n")
    .replace(
      _ENTRY_ANCHOR_RE,
      ' <span id="$1" class="memory-entry-anchor"></span>',
    );
  // ``surface:id`` must be tried before bare-surface because the bare
  // regex would otherwise match the surface prefix and leave ``:id``
  // dangling.
  const withSurfaceLinks = withAnchors.replace(
    _FOOTNOTE_DEF_LINKIFY_SURFACE_REF_RE,
    (_match, prefix: string, surface: string, entityId: string) => {
      const ref = `${surface}:${entityId}`;
      const url = `/memory/l1?ref=${encodeURIComponent(ref)}`;
      const label = _SURFACE_LABELS.get(surface);
      const title = recordTitles?.get(entityId);
      const shown = title
        ? asMarkdownText(title)
        : label
          ? t("{{place}}: open the record", { place: t(label) })
          : ref;
      return `${prefix}[${shown}](${url})`;
    },
  );
  const withEntryLinks = withSurfaceLinks.replace(
    _FOOTNOTE_DEF_LINKIFY_ENTRY_RE,
    (_match, prefix: string, entryId: string) => {
      // L2: entry id refers to a bullet in *this* doc → local anchor.
      // L3: entry id refers to a bullet in some L2 doc → resolver page
      //     does the surface lookup, then redirects.
      const href =
        layer === "L2"
          ? `#${entryId}`
          : `/memory/resolve?id=${encodeURIComponent(entryId)}`;
      return `${prefix}[${t("Open this key point")}](${href})`;
    },
  );
  // Bare surface name — only meaningful for L3 refs (new design).
  // Whitelist guards against linkifying arbitrary words that happen to
  // end up alone on a footnote definition line.
  return withEntryLinks.replace(
    _FOOTNOTE_DEF_LINKIFY_BARE_RE,
    (match, prefix: string, name: string) => {
      const label = _SURFACE_LABELS.get(name);
      if (!label) return match;
      return `${prefix}[${t("{{place}}: open its key points", { place: t(label) })}](/memory/l2/${name})`;
    },
  );
}

interface DocResponse {
  layer: Layer;
  key: string;
  content: string;
}

interface SnapshotResponse {
  entities?: { id: string; label: string }[];
}

interface LineRowDTO {
  number: number;
  kind: "title" | "blank" | "section" | "bullet";
  text: string;
  entry_id: string | null;
  section: string | null;
}

interface DocOverview {
  layer: Layer;
  key: string;
  exists: boolean;
  updated_at: string | null;
  entry_count: number;
  backlog: number;
}

const L3_NAV: MemoryNavEntry[] = [
  { key: "recent", icon: UserRound, label: "Recent summary" },
  { key: "profile", icon: UserRound, label: "User profile" },
  { key: "scope", icon: UserRound, label: "Knowledge scope" },
];

type ViewMode = "plain" | "lines";

export interface MemoryWorkbenchProps {
  layer: Layer;
  initialKey?: string;
  /**
   * Entry id to scroll into view + briefly highlight after the markdown
   * renders. Set by the deep-link contract (``?focus=m_xxx``) when the
   * user lands here from an L3 footnote click.
   */
  initialFocus?: string;
}

export default function MemoryWorkbench({
  layer,
  initialKey,
  initialFocus,
}: MemoryWorkbenchProps) {
  const { t } = useTranslation();
  const router = useRouter();
  const nav: MemoryNavEntry[] = layer === "L2" ? SURFACE_NAV : L3_NAV;
  const [docKey, setDocKey] = useState<string>(initialKey || nav[0].key);

  useEffect(() => {
    if (initialKey) setDocKey(initialKey);
  }, [initialKey]);

  const [overview, setOverview] = useState<Record<string, DocOverview>>({});
  // Every text is kept with the name of its document. Under another name it is
  // neither shown nor offered for editing: saving it would overwrite that one.
  const docId = `${layer}/${docKey}`;
  const [doc, setDoc] = useState<{ id: string; content: string } | null>(null);
  const [unread, setUnread] = useState<string | null>(null);
  const [numbered, setNumbered] = useState<{ id: string; lines: LineRowDTO[] } | null>(null);
  const loaded = doc?.id === docId;
  const content = loaded ? doc.content : "";
  const lines = numbered?.id === docId ? numbered.lines : [];
  const [view, setView] = useState<ViewMode>("plain");
  const [editing, setEditing] = useState(false);
  const [editorValue, setEditorValue] = useState("");
  // The text that the editing began with. A conversation can note something meanwhile.
  const [editorBase, setEditorBase] = useState("");
  const [saving, setSaving] = useState(false);
  const [running, setRunning] = useState(false);
  const [recordTitles, setRecordTitles] =
    useState<ReadonlyMap<string, string>>();
  const [toast, setToast] = useState("");
  // Focus is one-shot — once we've scrolled-to + flashed the anchor we
  // don't want subsequent content reloads (e.g. after a Run) to keep
  // re-scrolling. ``initialFocus`` seeds it; the effect clears it.
  const [pendingFocus, setPendingFocus] = useState<string | null>(
    initialFocus || null,
  );
  const previewRef = useRef<HTMLDivElement | null>(null);
  useViewFade(previewRef, editing ? "edit" : view);

  useEffect(() => {
    if (initialFocus) setPendingFocus(initialFocus);
  }, [initialFocus]);

  // The document that was chosen last: an answer for an earlier one is left.
  const wanted = useRef(docId);
  useEffect(() => {
    wanted.current = docId;
  }, [docId]);

  const loadOverview = useCallback(async () => {
    const res = await apiFetch(apiUrl("/api/memory/overview")).catch(() => null);
    if (!res?.ok) return; // The counts beside the names stay as they are.
    const data = await res.json();
    const map: Record<string, DocOverview> = {};
    for (const d of data.docs || []) {
      if (d.layer === layer) map[d.key] = d;
    }
    setOverview(map);
  }, [layer]);

  const loadDoc = useCallback(async () => {
    setUnread(null);
    try {
      const res = await apiFetch(apiUrl(`/api/memory/doc/${docId}`));
      if (!res.ok) throw new Error(await res.text());
      const data = (await res.json()) as DocResponse;
      if (wanted.current === docId) setDoc({ id: docId, content: data?.content || "" });
    } catch {
      if (wanted.current === docId) setUnread(docId);
    }
  }, [docId]);

  const loadLines = useCallback(async () => {
    const res = await apiFetch(apiUrl(`/api/memory/doc/${docId}/lines`)).catch(() => null);
    if (!res?.ok) return;
    const data = (await res.json()) as { lines: LineRowDTO[] };
    if (wanted.current === docId) setNumbered({ id: docId, lines: data?.lines || [] });
  }, [docId]);

  // Sources are listed by the title of the record they point to. Without
  // these titles the list still works; it then only names the place.
  useEffect(() => {
    if (layer !== "L2") return;
    let current = true;
    apiFetch(apiUrl(`/api/memory/snapshot/${docKey}`))
      .then((res) => (res.ok ? res.json() : null))
      .then((data: SnapshotResponse | null) => {
        if (!current) return;
        setRecordTitles(
          new Map(
            (data?.entities ?? []).map((one) => [
              one.id,
              recordTitle(one.label, t),
            ]),
          ),
        );
      })
      .catch(() => {});
    return () => {
      current = false;
    };
  }, [layer, docKey, t]);

  useEffect(() => {
    void loadOverview();
  }, [loadOverview]);
  useEffect(() => {
    void loadDoc();
    void loadLines();
  }, [loadDoc, loadLines]);
  useEffect(() => {
    if (!toast) return;
    const id = setTimeout(() => setToast(""), 2200);
    return () => clearTimeout(id);
  }, [toast]);

  // Scroll-to + flash the focused entry once the markdown is in the
  // DOM. Markdown renders via a dynamic import → we can't fire on
  // ``content`` change alone; wait a frame so the anchor span exists.
  // ``editing`` mode hides the rendered preview, so skip then.
  useEffect(() => {
    if (!pendingFocus || editing) return;
    if (!content || !previewRef.current) return;
    const anchorId = pendingFocus.startsWith("m_")
      ? pendingFocus
      : `m_${pendingFocus}`;
    let cancelled = false;
    const id = window.setTimeout(() => {
      if (cancelled) return;
      const span = document.getElementById(anchorId);
      // Highlight the bullet, not the zero-width anchor span.
      const li = (span?.closest("li") as HTMLElement | null) ?? span;
      if (!li) return;
      li.scrollIntoView({ block: "center", behavior: "smooth" });
      const prev = {
        outline: li.style.outline,
        outlineOffset: li.style.outlineOffset,
        borderRadius: li.style.borderRadius,
        transition: li.style.transition,
      };
      li.style.outline = "2px solid var(--primary)";
      li.style.outlineOffset = "4px";
      li.style.borderRadius = "6px";
      li.style.transition = "outline-color 1.4s ease-out";
      const clear = window.setTimeout(() => {
        li.style.outline = prev.outline;
        li.style.outlineOffset = prev.outlineOffset;
        li.style.borderRadius = prev.borderRadius;
        li.style.transition = prev.transition;
      }, 1800);
      // Consume the focus token so reloads don't re-trigger.
      setPendingFocus(null);
      return () => window.clearTimeout(clear);
    }, 80);
    return () => {
      cancelled = true;
      window.clearTimeout(id);
    };
  }, [pendingFocus, content, editing]);

  const selectDoc = useCallback(
    async (next: string) => {
      if (next === docKey) return;
      if (
        editing &&
        editorValue !== editorBase &&
        !(await askConfirm(
          t("Leave without saving? What you changed here is lost."),
          t("Leave without saving"),
        ))
      )
        return;
      setEditing(false);
      setDocKey(next);
      // Reflect selection in the URL so refresh + share keep state.
      router.replace(
        layer === "L2" ? `/memory/l2/${next}` : `/memory/l3/${next}`,
      );
    },
    [docKey, editing, editorValue, editorBase, layer, router, t],
  );

  const saveDoc = useCallback(async () => {
    setSaving(true);
    try {
      const res = await apiFetch(apiUrl(`/api/memory/doc/${docId}`), {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ content: editorValue, base: editorBase }),
      });
      if (!res.ok) throw new Error(await res.text());
      const stored = ((await res.json()) as DocResponse).content;
      setDoc({ id: docId, content: stored });
      setEditing(false);
      setToast(
        t(stored === editorValue ? "Saved" : "Saved. What was noted here meanwhile is kept as well."),
      );
      void loadLines();
    } catch (e) {
      setToast(calmActionError(e, "save"));
    } finally {
      setSaving(false);
    }
  }, [editorValue, editorBase, docId, t, loadLines]);

  const nicelabel = useMemo(() => {
    const entry = nav.find((n) => n.key === docKey);
    return entry ? t(entry.label) : docKey;
  }, [docKey, nav, t]);

  const handleRunComplete = useCallback(() => {
    void loadDoc();
    void loadLines();
    void loadOverview();
  }, [loadDoc, loadLines, loadOverview]);

  return (
    <div className={styles.page}>
      <div className={`${styles.body} ${styles.workbenchBody}`}>
        <MemoryPageBar layer={layer} label={nicelabel} />

        <div className={styles.workbench}>
          <aside className="min-h-0 overflow-y-auto rounded-2xl border border-[var(--border)] bg-[var(--card)] p-2">
            <ul className={styles.list}>
              {nav.map(({ key, icon: Icon, label }) => {
                const doc = overview[key];
                const active = key === docKey;
                return (
                  <li key={key}>
                    <button
                      type="button"
                      aria-current={active ? "true" : undefined}
                      onClick={() => void selectDoc(key)}
                      className={
                        "flex items-center gap-2 rounded-md px-2 py-1.5 text-left text-[12.5px] transition " +
                        (active
                          ? "bg-[var(--muted)] text-[var(--foreground)]"
                          : "text-[var(--muted-foreground)] hover:bg-[var(--muted)]/60 hover:text-[var(--foreground)]")
                      }
                    >
                      <Icon className="h-3.5 w-3.5 shrink-0" />
                      <span className="flex-1 truncate">{t(label)}</span>
                      {doc?.exists && (
                        <span className="rounded-full bg-[var(--background)] px-1.5 py-0.5 text-[10px] text-[var(--muted-foreground)]">
                          {doc.entry_count}
                        </span>
                      )}
                    </button>
                  </li>
                );
              })}
            </ul>
          </aside>

          <section className="flex min-h-0 min-w-0 flex-col gap-3">
            <div className="flex items-center justify-between gap-2">
              <ViewSwitch view={view} setView={setView} t={t} />
              {!editing ? (
                <button
                  data-anim="view"
                  type="button"
                  disabled={running || !loaded}
                  onClick={() => {
                    setEditorValue(content);
                    setEditorBase(content);
                    setEditing(true);
                  }}
                  className="inline-flex items-center gap-1.5 rounded-md border border-[var(--border)] bg-[var(--background)] px-2.5 py-1 text-[12px] transition hover:bg-[var(--muted)] disabled:opacity-50"
                >
                  <Pencil className="h-3.5 w-3.5" />
                  {t("Edit raw")}
                </button>
              ) : (
                <div data-anim="view" className="flex items-center gap-2">
                  <button
                    type="button"
                    onClick={() => setEditing(false)}
                    className="rounded-md border border-[var(--border)] bg-[var(--background)] px-3 py-1 text-[12px]"
                  >
                    {t("Cancel")}
                  </button>
                  <button
                    type="button"
                    onClick={() => void saveDoc()}
                    disabled={saving}
                    className="inline-flex items-center gap-1.5 rounded-md bg-[var(--primary)] px-3 py-1 text-[12px] text-[var(--primary-foreground)] disabled:opacity-50"
                  >
                    {saving ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                      <Save className="h-3.5 w-3.5" />
                    )}
                    {t("Save")}
                  </button>
                </div>
              )}
            </div>
            <div
              ref={previewRef}
              className={`${styles.preview} overflow-y-auto rounded-2xl border border-[var(--border)] bg-[var(--card)] p-5`}
            >
              {editing ? (
                <textarea
                  value={editorValue}
                  onChange={(e) => setEditorValue(e.target.value)}
                  aria-label={t("Edit raw")}
                  className="h-full w-full resize-none rounded-md border border-[var(--border)] bg-[var(--background)] p-3 font-mono text-[12.5px] outline-none focus:border-[var(--primary)]"
                />
              ) : unread === docId && !loaded ? (
                <LoadFailed
                  onRetry={() => {
                    void loadDoc();
                    void loadLines();
                  }}
                />
              ) : !loaded ? (
                <Loader2 className="mx-auto h-4 w-4 animate-spin text-[var(--muted-foreground)]" />
              ) : view === "lines" ? (
                <LineNumberedView lines={lines} layer={layer} t={t} />
              ) : content.trim().length > 0 ? (
                // The wrapper hides the default footnote backref arrow
                // (``data-footnote-backref``). Without this the rendered
                // doc has two clickable elements per footnote: the L1
                // text link we inject (correct) and the ↩ icon
                // remark-gfm auto-generates that jumps back to the
                // citation marker (confusing — users expect every link
                // in the footnote to go to L1).
                <div className="memory-doc-content [&_.data-footnote-backref]:hidden">
                  <MarkdownRenderer
                    content={prepareDocForRender(
                      content,
                      layer,
                      t,
                      recordTitles,
                    )}
                    variant="prose"
                    className="text-[14px]"
                    allowHtml
                  />
                </div>
              ) : (
                <EmptyState layer={layer} t={t} />
              )}
            </div>
            {toast && (
              <div className="self-start rounded-md border border-[var(--primary)]/30 bg-[var(--primary)]/10 px-3 py-1 text-[11.5px] text-[var(--primary)]">
                {toast}
              </div>
            )}
          </section>

          <aside className="min-h-0 min-w-0">
            <MemoryRunPanel
              layer={layer}
              docKey={docKey}
              editing={editing}
              onRunningChange={setRunning}
              onRunComplete={handleRunComplete}
              onDocUpdated={handleRunComplete}
            />
          </aside>
        </div>
      </div>
    </div>
  );
}

// ── Sub-components ──────────────────────────────────────────────────

function ViewSwitch({
  view,
  setView,
  t,
}: {
  view: ViewMode;
  setView: (v: ViewMode) => void;
  t: (k: string) => string;
}) {
  const items: { key: ViewMode; label: string; icon: LucideIcon }[] = [
    { key: "plain", label: t("Rendered"), icon: FileText },
    { key: "lines", label: t("Line numbers"), icon: Hash },
  ];
  return (
    <div className="inline-flex items-center gap-1 rounded-lg border border-[var(--border)] bg-[var(--background)] p-1">
      {items.map(({ key, label, icon: Icon }) => (
        <button
          key={key}
          type="button"
          onClick={() => setView(key)}
          className={
            "inline-flex items-center gap-1.5 rounded-md px-2.5 py-1 text-[11.5px] transition " +
            (view === key
              ? "bg-[var(--muted)] text-[var(--foreground)]"
              : "text-[var(--muted-foreground)] hover:bg-[var(--muted)]/60")
          }
        >
          <Icon className="h-3.5 w-3.5" />
          {label}
        </button>
      ))}
    </div>
  );
}

function LineNumberedView({
  lines,
  layer,
  t,
}: {
  lines: LineRowDTO[];
  layer: Layer;
  t: (k: string) => string;
}) {
  if (lines.length === 0) return <EmptyState layer={layer} t={t} />;
  const width = Math.max(2, String(lines[lines.length - 1].number).length);
  return (
    <pre className="overflow-x-auto whitespace-pre-wrap font-mono text-[12.5px] leading-relaxed text-[var(--foreground)]">
      {lines.map((line) => {
        const num = String(line.number).padStart(width, " ");
        const muted = line.kind === "blank" || line.kind === "title";
        return (
          <div
            key={line.number}
            className={
              muted
                ? "text-[var(--muted-foreground)]"
                : "text-[var(--foreground)]"
            }
          >
            <span className="select-none pr-3 text-[var(--muted-foreground)]">
              {num}:
            </span>
            {line.text || " "}
          </div>
        );
      })}
    </pre>
  );
}

function EmptyState({ layer, t }: { layer: Layer; t: (k: string) => string }) {
  const { icon: Icon } = MEMORY_LAYERS[layer];
  return (
    <div className="grid h-full min-h-[160px] place-items-center text-center text-[13px] text-[var(--muted-foreground)]">
      <div className="max-w-sm space-y-2">
        <Icon className="mx-auto h-6 w-6 opacity-60" />
        <p>
          {t(
            layer === "L2"
              ? "Nothing here yet. Press “Start tidying” to pick key points out of your study records."
              : "Nothing here yet. Press “Start tidying” to sum up your key points.",
          )}
        </p>
      </div>
    </div>
  );
}
