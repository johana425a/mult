"use client";

import { useSettings } from "@/features/settings/store/SettingsStore";
import { useStagedSettings } from "@/features/settings/store/useStagedSettings";
import { useCallback, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";

import LoadFailed from "@/components/common/LoadFailed";
import {
  getOwnLearnerProfile,
  type LearnerProfile,
} from "@/lib/profile-api";

const fields: Array<[keyof LearnerProfile, string]> = [
  ["age", "Age"],
  ["grade_level", "Grade level"],
  ["curriculum", "Curriculum"],
  ["language", "Preferred language"],
  ["reading_level", "Reading level"],
  ["explanation_style", "Explanation style"],
];

export default function LearnerProfileSettingsPage() {
  const { t } = useTranslation();
  const { draftRevision } = useSettings();
  const [live, setLive] = useState<LearnerProfile>({});
  const [profile, setProfile] = useStagedSettings("learner-profile", live, setLive);
  const [status, setStatus] = useState<"idle" | "loading" | "unread">("loading");

  const load = useCallback(
    () =>
      getOwnLearnerProfile()
        .then((value) => {
          setLive(value ?? {});
          setStatus("idle");
        })
        .catch(() => setStatus("unread")),
    [],
  );
  useEffect(() => {
    void load();
  }, [load, draftRevision]);

  const update = (key: keyof LearnerProfile, value: string) => {
    setProfile((current) => ({
      ...current,
      [key]:
        key === "age"
          ? value
            ? Number(value)
            : undefined
          : value || undefined,
    }));
  };

  return (
    <main className="mx-auto max-w-2xl px-6 py-8">
      <h1 className="text-xl font-semibold">{t("Learner profile")}</h1>
      <p className="mt-1 text-sm text-[var(--muted-foreground)]">
        {t("Personalize explanations and reading support for your account.")}
      </p>
      {/* Empty fields in place of what is stored would be saved over it. */}
      {status === "unread" && (
        <div className="mt-6">
          <LoadFailed onRetry={() => void load()} />
        </div>
      )}
      <div className="mt-6 grid gap-4 sm:grid-cols-2">
        {fields.map(([key, label]) => (
          <label key={key} className="grid gap-1 text-sm">
            <span>{t(label)}</span>
            <input
              disabled={status !== "idle"}
              type={key === "age" ? "number" : "text"}
              min={key === "age" ? 3 : undefined}
              max={key === "age" ? 120 : undefined}
              value={profile[key] ?? ""}
              onChange={(event) => update(key, event.target.value)}
              className="rounded-md border border-[var(--border)] bg-[var(--background)] px-3 py-2"
            />
          </label>
        ))}
      </div>
    </main>
  );
}
