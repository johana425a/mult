"use client";

import { tellFailure } from "@/lib/done-or-told";
import { askConfirm } from "@/lib/ask-confirm";
import { calmActionError } from "@/lib/learner-copy";
import Tooltip from "@/shared/ui/Tooltip";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AlertCircle,
  Bot,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  GitMerge,
  Loader2,
  Play,
  RotateCcw,
  ScanSearch,
  Sparkles,
  Square,
  Trash2,
  Undo2,
  type LucideIcon,
} from "lucide-react";
import { useTranslation } from "react-i18next";

import {
  listLLMOptions,
  llmSelectionKey,
  sameLLMSelection,
  type LLMOption,
} from "@/lib/llm-options";
import type { LLMSelection } from "@/features/chat/model/protocol";
import { apiFetch, apiUrl } from "@/lib/api";
import { useMemoryRun, type RunMode } from "@/components/memory/useMemoryRun";
import {
  describeRun,
  partTitle,
  type RunNote,
  type RunPart,
} from "@/components/memory/memory-run-lines";

interface MemoryRunPanelProps {
  layer: "L2" | "L3";
  docKey: string;
  /** The text is open for editing: a run would write over it. */
  editing?: boolean;
  onRunningChange?: (running: boolean) => void;
  onRunComplete?: () => void;
  onDocUpdated?: () => void;
}

interface MemorySettingsDTO {
  update: { l2_budget: number; l3_budget: number };
  audit: { l2_budget: number; l3_budget: number };
  dedup: { iterations: number; auto_after_update: boolean };
}

const MODE_META: {
  key: RunMode;
  icon: LucideIcon;
  tKey: string;
  about: Record<"L2" | "L3", string>;
}[] = [
  {
    key: "update",
    icon: Sparkles,
    tKey: "Update memory",
    about: {
      L2: "Reads the study records it has not read yet and notes what is worth keeping.",
      L3: "Reads the new key points and updates what is known about you.",
    },
  },
  {
    key: "audit",
    icon: ScanSearch,
    tKey: "Audit memory",
    about: {
      L2: "Compares each point with the record it comes from and corrects mistakes.",
      L3: "Compares each point with the key points it comes from and corrects mistakes.",
    },
  },
  {
    key: "dedup",
    icon: GitMerge,
    tKey: "Dedup",
    about: {
      L2: "Merges points that say the same thing.",
      L3: "Merges points that say the same thing.",
    },
  },
];

export default function MemoryRunPanel({
  layer,
  docKey,
  editing = false,
  onRunningChange,
  onRunComplete,
  onDocUpdated,
}: MemoryRunPanelProps) {
  const { t, i18n } = useTranslation();
  const { run, events, status, error, isRunning, start, cancel, undo, clear } =
    useMemoryRun(layer, docKey);

  const [mode, setMode] = useState<RunMode>("update");
  useEffect(() => {
    onRunningChange?.(isRunning);
  }, [isRunning, onRunningChange]);
  // Per-mode overrides keep typed values stable while the user flips between
  // modes — each mode has its own input value, defaulting to the settings
  // value when no override exists. Avoids setState-in-effect entirely.
  const [overrides, setOverrides] = useState<Record<RunMode, number | null>>({
    update: null,
    audit: null,
    dedup: null,
  });
  const budgetOverride = mode === "dedup" ? null : overrides[mode];
  const iterationsOverride = mode === "dedup" ? overrides.dedup : null;
  const setBudgetOverride = useCallback(
    (v: number | null) => setOverrides((prev) => ({ ...prev, [mode]: v })),
    [mode],
  );
  const setIterationsOverride = useCallback(
    (v: number | null) => setOverrides((prev) => ({ ...prev, dedup: v })),
    [],
  );
  const [selection, setSelection] = useState<LLMSelection | null>(null);
  const [activeDefault, setActiveDefault] = useState<LLMSelection | null>(null);
  const [modelOptions, setModelOptions] = useState<LLMOption[]>([]);
  const [modelLoading, setModelLoading] = useState(true);
  const [modelError, setModelError] = useState(false);
  const [settings, setSettings] = useState<MemorySettingsDTO | null>(null);

  // Load LLM options + memory settings once.
  useEffect(() => {
    setModelLoading(true);
    void (async () => {
      try {
        const data = await listLLMOptions();
        setModelOptions(data.options);
        setActiveDefault(data.active);
        setModelError(false);
      } catch {
        setModelOptions([]);
        setModelError(true);
      } finally {
        setModelLoading(false);
      }
    })();
    void (async () => {
      // Without them a run takes the numbers the server has.
      const res = await apiFetch(apiUrl("/api/memory/settings")).catch(() => null);
      if (res?.ok) setSettings((await res.json()) as MemorySettingsDTO);
    })();
  }, []);

  const defaultBudget = useMemo(() => {
    if (!settings) return null;
    if (mode === "update") {
      return layer === "L2"
        ? settings.update.l2_budget
        : settings.update.l3_budget;
    }
    if (mode === "audit") {
      return layer === "L2"
        ? settings.audit.l2_budget
        : settings.audit.l3_budget;
    }
    return null;
  }, [settings, mode, layer]);
  const defaultIterations = settings?.dedup.iterations ?? null;
  const budget = budgetOverride ?? defaultBudget ?? ("" as const);
  const iterations = iterationsOverride ?? defaultIterations ?? ("" as const);

  const effectiveSelection = useMemo(
    () => selection ?? activeDefault ?? null,
    [selection, activeDefault],
  );
  const handleRun = useCallback(() => {
    if (isRunning || editing) return;
    const llmSelection = effectiveSelection
      ? {
          profile_id: effectiveSelection.profile_id,
          model_id: effectiveSelection.model_id,
        }
      : null;
    if (mode === "dedup") {
      void start({
        mode,
        iterations: typeof iterations === "number" ? iterations : undefined,
        llmSelection,
        language: i18n.language || "en",
      });
    } else {
      void start({
        mode,
        budget: typeof budget === "number" ? budget : undefined,
        llmSelection,
        language: i18n.language || "en",
      });
    }
  }, [
    isRunning,
    editing,
    mode,
    iterations,
    budget,
    effectiveSelection,
    i18n.language,
    start,
  ]);

  // Notify parent when a run finishes (success or otherwise) so the doc
  // preview can refresh.
  const lastCompleted = useRef<string | null>(null);
  useEffect(() => {
    if (!run || isRunning) return;
    if (
      run.status === "done" ||
      run.status === "cancelled" ||
      run.status === "error"
    ) {
      if (lastCompleted.current !== run.id) {
        lastCompleted.current = run.id;
        onRunComplete?.();
      }
    }
  }, [run, isRunning, onRunComplete]);

  const lastDocEvent = useRef<number | null>(null);
  useEffect(() => {
    if (!onDocUpdated) return;
    const latest = [...events]
      .reverse()
      .find(
        (ev) =>
          ev.payload.stage === "doc_updated" ||
          ev.payload.stage === "undo_applied",
      );
    if (!latest || lastDocEvent.current === latest.seq) return;
    lastDocEvent.current = latest.seq;
    onDocUpdated();
  }, [events, onDocUpdated]);

  const undoDepth = useMemo(() => {
    let depth = run?.undo_count ?? 0;
    for (const ev of events) {
      const value = ev.payload.undo_depth;
      if (
        (ev.payload.stage === "doc_updated" ||
          ev.payload.stage === "undo_applied") &&
        typeof value === "number"
      ) {
        depth = value;
      }
    }
    return depth;
  }, [events, run?.undo_count]);

  const handleUndo = useCallback(() => {
    if (isRunning || editing || undoDepth <= 0) return;
    void undo();
  }, [isRunning, editing, undo, undoDepth]);

  const handleReset = useCallback(async () => {
    if (isRunning || editing) return;
    const sure = await askConfirm(
      `${t("Reset this memory?")} ${t("This deletes the file and the record of what has been read. The next update reads everything again from the start.")}`,
      t("Reset"),
    );
    if (!sure) return;
    try {
      const res = await apiFetch(
        apiUrl(`/api/memory/doc/${layer}/${encodeURIComponent(docKey)}/reset`),
        { method: "POST" },
      );
      if (!res.ok) {
        const detail = await res.text();
        throw new Error(
          detail || t("reset failed: {{status}}", { status: res.status }),
        );
      }
      // Clear local run trace + tell the parent workbench to re-fetch the
      // (now empty) doc, line view, and overview badge.
      clear();
      onDocUpdated?.();
    } catch (e) {
      tellFailure(e, "action");
    }
  }, [isRunning, editing, t, layer, docKey, clear, onDocUpdated]);

  const lines = useMemo(
    () => describeRun(events, run?.mode ?? mode, layer),
    [events, run?.mode, mode, layer],
  );
  const reading = lines.some(
    (line) => line.kind === "part" && line.state === "reading",
  );
  const about = MODE_META.find(({ key }) => key === mode)!.about[layer];

  return (
    <div className="flex h-full min-h-0 flex-col rounded-2xl border border-[var(--border)] bg-[var(--card)]">
      <header className="flex items-center justify-between gap-2 border-b border-[var(--border)] px-3 py-2">
        <h2 className="flex items-center gap-1.5 text-[12.5px] font-semibold text-[var(--foreground)]">
          <Sparkles className="h-3.5 w-3.5 text-[var(--muted-foreground)]" />
          {t("Tidy memory")}
        </h2>
        <Tooltip
          label={t(
            "Empties this memory. The next update reads all records again.",
          )}
          side="top"
        >
          <button
            type="button"
            onClick={() => void handleReset()}
            disabled={isRunning || editing}
            className="inline-flex items-center gap-1 rounded-md px-2 py-0.5 text-[11px] text-[var(--muted-foreground)] hover:bg-[var(--muted)] hover:text-[var(--foreground)] disabled:opacity-40"
          >
            <RotateCcw className="h-3 w-3" />
            <span>{t("Reset")}</span>
          </button>
        </Tooltip>
      </header>

      <div className="space-y-2.5 border-b border-[var(--border)] bg-[var(--background)]/40 px-3 py-3">
        <div className="grid grid-cols-3 gap-1.5">
          {MODE_META.map(({ key, icon: Icon, tKey }) => (
            <button
              key={key}
              type="button"
              disabled={isRunning}
              aria-pressed={mode === key}
              onClick={() => setMode(key)}
              className={
                "inline-flex min-w-0 items-center justify-center gap-1 rounded-full border border-[var(--border)] px-2 py-1 text-[11.5px] transition disabled:opacity-50 " +
                (mode === key
                  ? "bg-[var(--muted)] text-[var(--foreground)]"
                  : "bg-[var(--background)] text-[var(--muted-foreground)] hover:text-[var(--foreground)]")
              }
            >
              <Icon className="h-3 w-3 shrink-0" />
              <span className="truncate">{t(tKey)}</span>
            </button>
          ))}
        </div>
        <p className="text-[12px] leading-relaxed text-[var(--muted-foreground)]">
          {t(about)}
        </p>
        <div className="grid grid-cols-2 gap-1.5">
          <ModelPill
            options={modelOptions}
            value={selection ?? activeDefault}
            loading={modelLoading}
            error={modelError}
            disabled={isRunning}
            onChange={(next) => setSelection(next)}
            t={t}
          />
          {mode === "dedup" ? (
            <NumberInput
              value={iterations}
              setValue={(v) => setIterationsOverride(v === "" ? null : v)}
              label={t("Times at most")}
              min={1}
              max={20}
              disabled={isRunning}
            />
          ) : (
            <NumberInput
              value={budget}
              setValue={(v) => setBudgetOverride(v === "" ? null : v)}
              label={t("Parts at most")}
              min={1}
              max={200}
              disabled={isRunning}
            />
          )}
        </div>
        {isRunning ? (
          <button
            type="button"
            onClick={() => void cancel()}
            className="inline-flex h-8 w-full items-center justify-center gap-1.5 rounded-lg border border-[var(--border)] bg-[var(--background)] text-[12.5px] font-medium text-[var(--foreground)] transition hover:bg-[var(--muted)]"
          >
            <Square className="h-3 w-3" />
            {t("Stop")}
          </button>
        ) : (
          <button
            type="button"
            onClick={handleRun}
            disabled={editing}
            className="inline-flex h-8 w-full items-center justify-center gap-1.5 rounded-lg bg-[var(--primary)] text-[12.5px] font-medium text-[var(--primary-foreground)] transition hover:opacity-90 disabled:opacity-50"
          >
            <Play className="h-3 w-3" />
            {t("Start tidying")}
          </button>
        )}
        {editing && (
          <p
            data-anim="view"
            className="text-[11.5px] text-[var(--muted-foreground)]"
          >
            {t("Save or cancel your changes first.")}
          </p>
        )}
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto px-3 py-3">
        {events.length === 0 && status === "idle" ? (
          <p className="px-1 text-[12px] leading-relaxed text-[var(--muted-foreground)]">
            {t("What is read and what is noted appears here, step by step.")}
          </p>
        ) : (
          <ol className="space-y-1.5" aria-live="polite">
            {lines.map((line) =>
              line.kind === "part" ? (
                <PartRow key={line.id} part={line} t={t} />
              ) : (
                <NoteRow key={line.id} note={line} t={t} />
              ),
            )}
            {isRunning && !reading && (
              <li className="flex items-center gap-2 px-1 py-1 text-[12px] text-[var(--muted-foreground)]">
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
                {t("Working…")}
              </li>
            )}
            {error && (
              <li className="flex items-start gap-2 rounded-md border border-red-500/30 bg-red-500/5 px-2.5 py-1.5 text-[12px] text-red-500">
                <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                {error}
              </li>
            )}
          </ol>
        )}
        {run && events.length > 0 && !isRunning && (
          <div
            data-anim="view"
            className="mt-3 flex flex-wrap items-center gap-1.5"
          >
            {undoDepth > 0 && (
              <button
                type="button"
                onClick={handleUndo}
                disabled={editing}
                className="inline-flex items-center gap-1 rounded-md border border-[var(--border)] px-2 py-1 text-[11.5px] text-[var(--foreground)] transition hover:bg-[var(--muted)] disabled:opacity-40"
              >
                <Undo2 className="h-3 w-3" />
                {t("Undo last memory edit")}
              </button>
            )}
            <button
              type="button"
              onClick={clear}
              className="inline-flex items-center gap-1 rounded-md px-2 py-1 text-[11.5px] text-[var(--muted-foreground)] transition hover:bg-[var(--muted)] hover:text-[var(--foreground)]"
            >
              <Trash2 className="h-3 w-3" />
              {t("Clear these steps")}
            </button>
          </div>
        )}
      </div>
    </div>
  );
}

// ── What the run says ────────────────────────────────────────────────

type Translate = (key: string, values?: Record<string, unknown>) => string;

const NOTE_LOOK: Record<
  RunNote["tone"],
  { icon: LucideIcon; className: string }
> = {
  ok: {
    icon: CheckCircle2,
    className: "text-emerald-600 dark:text-emerald-400",
  },
  warn: { icon: AlertCircle, className: "text-amber-600 dark:text-amber-400" },
  muted: { icon: Check, className: "text-[var(--muted-foreground)]" },
};

function NoteRow({ note, t }: { note: RunNote; t: Translate }) {
  const { icon: Icon, className } = NOTE_LOOK[note.tone];
  return (
    <li className="flex items-start gap-2 px-1 py-0.5 text-[12px] leading-relaxed text-[var(--foreground)]">
      <Icon className={`mt-[3px] h-3.5 w-3.5 shrink-0 ${className}`} />
      <div className="min-w-0 break-words">
        {note.problem && (
          <p>{calmActionError(new Error(note.problem), "action")}</p>
        )}
        <p>{t(note.text, note.values)}</p>
      </div>
    </li>
  );
}

function PartRow({ part, t }: { part: RunPart; t: Translate }) {
  const [open, setOpen] = useState(false);
  const title = partTitle(part);
  return (
    <li className="rounded-md bg-[var(--muted)]/40 text-[12px]">
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
        className="flex w-full items-center gap-2 rounded-md px-1 py-1 text-left text-[var(--muted-foreground)] transition hover:bg-[var(--muted)] hover:text-[var(--foreground)]"
      >
        {part.state === "reading" ? (
          <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin" />
        ) : part.state === "failed" ? (
          <AlertCircle className="h-3.5 w-3.5 shrink-0 text-amber-600 dark:text-amber-400" />
        ) : (
          <Check className="h-3.5 w-3.5 shrink-0" />
        )}
        <span className="min-w-0 flex-1 text-[var(--foreground)]">
          {t(title.text, title.values)}
          {part.again && (
            <span className="ml-1.5 text-[var(--muted-foreground)]">
              {t("asked once more")}
            </span>
          )}
        </span>
        <span className="shrink-0 text-[11px]">{t("Details")}</span>
        {open ? (
          <ChevronDown className="h-3 w-3 shrink-0" />
        ) : (
          <ChevronRight className="h-3 w-3 shrink-0" />
        )}
      </button>
      {open && (
        <div data-anim="fold" className="space-y-2 px-2 pb-2 pt-1">
          <PartText
            label={t("What the model is asked to do")}
            body={part.systemPrompt}
          />
          <PartText
            label={t("What it was given to read")}
            body={part.userPrompt}
          />
          <PartText label={t("What it answered")} body={part.response} />
        </div>
      )}
    </li>
  );
}

function PartText({ label, body }: { label: string; body: string }) {
  if (!body) return null;
  return (
    <div>
      <p className="mb-1 text-[11px] text-[var(--muted-foreground)]">{label}</p>
      <pre className="max-h-48 overflow-y-auto whitespace-pre-wrap break-words rounded bg-[var(--background)] px-2 py-1.5 font-mono text-[10.5px] text-[var(--foreground)]">
        {body}
      </pre>
    </div>
  );
}

// ── Composer pieces ─────────────────────────────────────────────────

function NumberInput({
  value,
  setValue,
  label,
  min,
  max,
  disabled,
}: {
  value: number | "";
  setValue: (n: number | "") => void;
  label: string;
  min: number;
  max: number;
  disabled: boolean;
}) {
  return (
    <label className="flex w-full items-center justify-between gap-1 rounded-full border border-[var(--border)] bg-[var(--background)] px-2.5 py-1 text-[11.5px] text-[var(--muted-foreground)]">
      <span className="truncate">{label}</span>
      <input
        type="number"
        value={value}
        min={min}
        max={max}
        disabled={disabled}
        onChange={(e) => {
          const v = e.target.value;
          if (v === "") return setValue("");
          const n = parseInt(v, 10);
          if (!Number.isNaN(n)) setValue(Math.max(min, Math.min(max, n)));
        }}
        className="w-10 shrink-0 bg-transparent text-right text-[11.5px] text-[var(--foreground)] outline-none"
      />
    </label>
  );
}

interface ModelPillProps {
  options: LLMOption[];
  value: LLMSelection | null;
  loading: boolean;
  error: boolean;
  disabled: boolean;
  onChange: (next: LLMSelection | null) => void;
  t: (k: string) => string;
}

function ModelPill({
  options,
  value,
  loading,
  error,
  disabled,
  onChange,
  t,
}: ModelPillProps) {
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      if (!rootRef.current?.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", onDown);
    return () => document.removeEventListener("mousedown", onDown);
  }, [open]);

  const selectedOption = useMemo(
    () => options.find((o) => sameLLMSelection(o, value)) ?? null,
    [options, value],
  );
  const label = loading
    ? t("Loading models")
    : error
      ? t("Models unavailable")
      : selectedOption?.model_name || t("Default model");
  const inactive = disabled || loading || error || options.length === 0;

  return (
    <div ref={rootRef} className="relative w-full min-w-0 [&>span]:w-full">
      <Tooltip
        label={
          selectedOption
            ? `${selectedOption.profile_name} | ${selectedOption.provider}`
            : label
        }
        side="top"
      >
        <button
          type="button"
          disabled={inactive}
          onClick={() => setOpen(!open)}
          className={
            "flex w-full min-w-0 items-center gap-1 rounded-full border border-[var(--border)] bg-[var(--background)] px-2.5 py-1 text-[11.5px] text-[var(--foreground)] transition hover:bg-[var(--muted)]/60 disabled:opacity-50 " +
            (open ? "border-[var(--primary)]/40" : "")
          }
        >
          <Bot className="h-3 w-3 shrink-0 text-[var(--muted-foreground)]" />
          <span className="flex-1 truncate text-left">{label}</span>
          <ChevronDown className="h-3 w-3 shrink-0 text-[var(--muted-foreground)]" />
        </button>
      </Tooltip>

      {open && !inactive && (
        <div
          data-anim="pop"
          className="absolute right-0 top-full z-30 mt-1 max-h-72 w-[min(320px,calc(100vw-32px))] overflow-y-auto rounded-xl border border-[var(--border)] bg-[var(--card)] p-1 shadow-lg"
        >
          {options.map((opt) => {
            const active = sameLLMSelection(opt, value);
            return (
              <button
                key={llmSelectionKey(opt)}
                type="button"
                onClick={() => {
                  onChange({
                    profile_id: opt.profile_id,
                    model_id: opt.model_id,
                  });
                  setOpen(false);
                }}
                className={
                  "flex w-full items-center justify-between gap-2 rounded-md px-2 py-1.5 text-left text-[11.5px] transition hover:bg-[var(--muted)] " +
                  (active
                    ? "bg-[var(--muted)] text-[var(--foreground)]"
                    : "text-[var(--muted-foreground)]")
                }
              >
                <span className="flex min-w-0 flex-1 items-baseline gap-2">
                  <span className="truncate text-[var(--foreground)]">
                    {opt.model_name}
                  </span>
                  <span className="shrink-0 text-[10px] opacity-60">
                    {opt.provider}
                  </span>
                </span>
                {opt.is_active_default && (
                  <span className="shrink-0 rounded bg-[var(--primary)]/10 px-1 py-0.5 text-[9.5px] uppercase text-[var(--primary)]">
                    {t("default")}
                  </span>
                )}
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
}
