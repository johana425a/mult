"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { Loader2 } from "lucide-react";
import { useTranslation } from "react-i18next";

import { settingsErrorText } from "@/lib/learner-copy";
import { apiFetch, apiUrl } from "@/lib/api";
import { EXTENSION_ENDPOINTS } from "@/lib/settings-extensions";
import {
  AdvancedSettings,
  SettingRow,
  SettingSection,
  SettingsPageHeader,
} from "@/components/settings/shared";
import { useSettings } from "@/features/settings/store/SettingsStore";

interface MemorySettingsDTO {
  update: { l2_budget: number; l3_budget: number };
  audit: { l2_budget: number; l3_budget: number };
  dedup: { iterations: number; auto_after_update: boolean };
  merge: {
    auto_after_update: boolean;
    auto_after_audit: boolean;
    auto_after_dedup: boolean;
  };
  chunking: {
    overlap_ratio: number;
    boundary: "paragraph" | "sentence";
    min_chunk_chars: number;
    max_chunk_chars: number;
  };
  reference: {
    enforce_required: boolean;
    drop_invalid_refs: boolean;
  };
}

type MemoryEdits = {
  [K in keyof MemorySettingsDTO]?: Partial<MemorySettingsDTO[K]>;
};

function memoryEdits(before: MemorySettingsDTO, after: MemorySettingsDTO): MemoryEdits {
  const edits: MemoryEdits = {};
  for (const group of Object.keys(before) as (keyof MemorySettingsDTO)[]) {
    const previous: Record<string, unknown> = before[group];
    const changed = Object.entries(after[group]).filter(
      ([name, value]) => value !== previous[name],
    );
    if (changed.length) edits[group] = Object.fromEntries(changed);
  }
  return edits;
}

function withEdits(live: MemorySettingsDTO, edits?: MemoryEdits): MemorySettingsDTO {
  if (!edits) return live;
  const groups = Object.keys(live) as (keyof MemorySettingsDTO)[];
  return groups.reduce(
    (result, group) => edits[group]
      ? { ...result, [group]: { ...live[group], ...edits[group] } }
      : result,
    live,
  );
}

export default function MemorySettingsPage() {
  const { t } = useTranslation();
  const { registerExtension, pendingExtensionPayload, draftRevision } =
    useSettings();
  const [error, setError] = useState<string | null>(null);
  const [settings, setSettings] = useState<MemorySettingsDTO | null>(null);
  const [serverSnapshot, setServerSnapshot] =
    useState<MemorySettingsDTO | null>(null);

  useEffect(() => {
    let cancelled = false;
    void apiFetch(apiUrl(EXTENSION_ENDPOINTS.memory))
      .then((res) => {
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        return res.json() as Promise<MemorySettingsDTO>;
      })
      .then((data) => {
        if (cancelled) return;
        // A pending edit outlives the page it was made on; the server value is
        // the baseline dirtiness is measured against either way.
        const pending = pendingExtensionPayload("memory") as MemoryEdits | undefined;
        setSettings(withEdits(data, pending));
        setServerSnapshot(data);
        setError(null);
      })
      .catch((err) => {
        if (!cancelled)
          setError(settingsErrorText(err));
      });
    return () => {
      cancelled = true;
    };
  }, [draftRevision, pendingExtensionPayload]);

  // Apply uses this same payload even when the user has left the memory page.
  const payload = useMemo(
    () => settings && serverSnapshot ? memoryEdits(serverSnapshot, settings) : null,
    [serverSnapshot, settings],
  );
  const dirty = !!payload && Object.keys(payload).length > 0;

  const save = useCallback(async () => {
    if (!settings || !dirty) return;
    const res = await apiFetch(apiUrl(EXTENSION_ENDPOINTS.memory), {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = (await res.json()) as MemorySettingsDTO;
    // Edits made after Apply was clicked belong to the next draft.
    setSettings((latest) =>
      latest && latest !== settings ? withEdits(data, memoryEdits(settings, latest)) : data,
    );
    setServerSnapshot(data);
  }, [dirty, payload, settings]);

  useEffect(() => {
    registerExtension("memory", { dirty, save, payload });
    return () => registerExtension("memory", null);
  }, [dirty, save, payload, registerExtension]);

  function patch<K extends keyof MemorySettingsDTO>(
    key: K,
    value: Partial<MemorySettingsDTO[K]>,
  ) {
    if (!settings) return;
    setSettings({ ...settings, [key]: { ...settings[key], ...value } });
  }

  if (error)
    return (
      <p role="alert" className="text-sm text-red-600 dark:text-red-400">
        {t("Failed to load settings.")} {error}
      </p>
    );

  if (!settings) {
    return (
      <div className="grid h-[60vh] place-items-center text-[13px] text-[var(--muted-foreground)]">
        <Loader2 className="h-4 w-4 animate-spin" />
      </div>
    );
  }

  return (
    <div data-tour="tour-memory">
      <SettingsPageHeader
        title={t("Memory")}
        description={t("How your learning records are turned into memory. What has been remembered can be read and changed under Memory in the learning space.")}
        actions={
          <Link href="/memory" className="text-[13px] underline underline-offset-4">
            {t("Open memory")}
          </Link>
        }
      />
      <SettingSection title={t("Keeping memory tidy")}>
        <ToggleRow
          label={t("Remove repeated content after each update")}
          help={t("The same point learned in several places is then kept once.")}
          value={settings.dedup.auto_after_update}
          onChange={(v) => patch("dedup", { auto_after_update: v })}
        />
        <ToggleRow
          label={t("Keep only what has a source")}
          help={t("Everything remembered must point to the record it came from; anything without one is dropped.")}
          value={settings.reference.enforce_required}
          onChange={(v) => patch("reference", { enforce_required: v })}
        />
      </SettingSection>

      <AdvancedSettings>
        <SettingSection
          title={t("Updating memory")}
          description={t("How many passages of your records are read when looking for something worth remembering. More takes longer and uses more of your model credit.")}
        >
          <NumberRow
            label={t("Passages for one area")}
            help={t("For example, only what you did in chats.")}
            value={settings.update.l2_budget}
            onChange={(n) => patch("update", { l2_budget: n })}
            min={1}
            max={200}
          />
          <NumberRow
            label={t("Passages for the overall summary")}
            help={t("When the areas are brought together.")}
            value={settings.update.l3_budget}
            onChange={(n) => patch("update", { l3_budget: n })}
            min={1}
            max={200}
          />
        </SettingSection>

        <SettingSection
          title={t("Checking memory")}
          description={t("How many passages are read when memory is compared line by line with the original records.")}
        >
          <NumberRow
            label={t("Passages for one area")}
            value={settings.audit.l2_budget}
            onChange={(n) => patch("audit", { l2_budget: n })}
            min={1}
            max={200}
          />
          <NumberRow
            label={t("Passages for the overall summary")}
            value={settings.audit.l3_budget}
            onChange={(n) => patch("audit", { l3_budget: n })}
            min={1}
            max={200}
          />
        </SettingSection>

        <SettingSection
          title={t("Removing repeated content")}
          description={t("The whole memory is read again until nothing repeats, at most this many times.")}
        >
          <NumberRow
            label={t("Times at most")}
            value={settings.dedup.iterations}
            onChange={(n) => patch("dedup", { iterations: n })}
            min={1}
            max={20}
          />
        </SettingSection>

        <SettingSection
          title={t("Tidying sources")}
          description={t("Sources listed twice are joined and numbered again. This does not use the model and is safe at any time.")}
        >
          <ToggleRow
            label={t("After updating")}
            value={settings.merge.auto_after_update}
            onChange={(v) => patch("merge", { auto_after_update: v })}
          />
          <ToggleRow
            label={t("After checking")}
            value={settings.merge.auto_after_audit}
            onChange={(v) => patch("merge", { auto_after_audit: v })}
          />
          <ToggleRow
            label={t("After removing repeated content")}
            value={settings.merge.auto_after_dedup}
            onChange={(v) => patch("merge", { auto_after_dedup: v })}
          />
          <ToggleRow
            label={t("When a source is wrong, drop only that source")}
            help={t("When off, one wrong source drops the whole item.")}
            value={settings.reference.drop_invalid_refs}
            onChange={(v) => patch("reference", { drop_invalid_refs: v })}
          />
        </SettingSection>

        <SettingSection
          title={t("Splitting long records")}
          description={t("Long records are read passage by passage.")}
        >
          <NumberRow
            label={t("Overlap between passages")}
            help={t("The share of a passage repeated in the next one, 0–0.5.")}
            value={settings.chunking.overlap_ratio}
            onChange={(n) => patch("chunking", { overlap_ratio: n })}
            min={0}
            max={0.5}
            step={0.05}
            isFloat
          />
          <SelectRow
            label={t("Where to split")}
            value={settings.chunking.boundary}
            options={[
              { value: "paragraph", label: t("Paragraph") },
              { value: "sentence", label: t("Sentence") },
            ]}
            onChange={(v) =>
              patch("chunking", { boundary: v as "paragraph" | "sentence" })
            }
          />
          <NumberRow
            label={t("Shortest passage (characters)")}
            value={settings.chunking.min_chunk_chars}
            onChange={(n) => patch("chunking", { min_chunk_chars: n })}
            min={200}
            max={64000}
            step={100}
          />
          <NumberRow
            label={t("Longest passage (characters)")}
            value={settings.chunking.max_chunk_chars}
            onChange={(n) => patch("chunking", { max_chunk_chars: n })}
            min={200}
            max={64000}
            step={100}
          />
        </SettingSection>
      </AdvancedSettings>
    </div>
  );
}

// ── Field components ────────────────────────────────────────────────

interface NumberRowProps {
  label: string;
  help?: string;
  value: number;
  onChange: (n: number) => void;
  min?: number;
  max?: number;
  step?: number;
  isFloat?: boolean;
}

function NumberRow({
  label,
  help,
  value,
  onChange,
  min,
  max,
  step = 1,
  isFloat = false,
}: NumberRowProps) {
  return (
    <SettingRow
      title={label}
      description={help}
      control={(labels) => (
        <input
          {...labels}
          type="number"
          value={value}
          min={min}
          max={max}
          step={step}
          onChange={(e) => {
            const raw = e.target.value;
            if (raw === "") return;
            const n = isFloat ? parseFloat(raw) : parseInt(raw, 10);
            if (!Number.isNaN(n)) onChange(n);
          }}
          className="w-24 rounded-md border border-[var(--border)] bg-[var(--background)] px-2 py-1 text-right text-[12px] outline-none focus:border-[var(--primary)]"
        />
      )}
    />
  );
}

interface ToggleRowProps {
  label: string;
  help?: string;
  value: boolean;
  onChange: (v: boolean) => void;
}

function ToggleRow({ label, help, value, onChange }: ToggleRowProps) {
  return (
    <SettingRow
      title={label}
      description={help}
      control={(labels) => (
        <button
          {...labels}
          type="button"
          role="switch"
          aria-checked={value}
          onClick={() => onChange(!value)}
          className={
            "relative inline-flex h-5 w-9 items-center rounded-full transition " +
            (value ? "bg-[var(--primary)]" : "bg-[var(--muted)]")
          }
        >
          <span
            className={
              "inline-block h-4 w-4 transform rounded-full bg-white shadow ds-switch-thumb " +
              (value ? "translate-x-4" : "translate-x-0.5")
            }
          />
        </button>
      )}
    />
  );
}

interface SelectRowProps {
  label: string;
  help?: string;
  value: string;
  options: { value: string; label: string }[];
  onChange: (v: string) => void;
}

function SelectRow({ label, help, value, options, onChange }: SelectRowProps) {
  return (
    <SettingRow
      title={label}
      description={help}
      control={
        <div className="flex gap-0.5 rounded-lg bg-[var(--muted)] p-0.5">
          {options.map((o) => (
            <button
              key={o.value}
              type="button"
              onClick={() => onChange(o.value)}
              className={
                "rounded-md px-2.5 py-1 text-[12px] transition-all " +
                (value === o.value
                  ? "bg-[var(--card)] font-medium text-[var(--foreground)] shadow-sm"
                  : "text-[var(--muted-foreground)] hover:text-[var(--foreground)]")
              }
            >
              {o.label}
            </button>
          ))}
        </div>
      }
    />
  );
}
