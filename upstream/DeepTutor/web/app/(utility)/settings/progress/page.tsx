"use client";

import { FeaturePage, PageHeader } from '@/components/layout/FeaturePage'
import { useEffect, useState } from "react";
import Link from "next/link";
import { useTranslation } from "react-i18next";

import {
  listLearningRecords,
  type LearningRecords,
} from "@/lib/learning-records-api";
import { listReadingLibraryMaterials } from "@/lib/reading-workspace-api";
import { MASTERY_HOME } from "@/lib/learning-routes";

const RESULT_NAMES: Record<string, string> = {
  card: "Reading card",
  quiz: "Quiz",
  feedback: "Answer feedback",
  browser_speech: "Read aloud",
};

function percent(value: number): number {
  return Math.round(value * 100);
}

export default function LearningProgressPage() {
  const { t } = useTranslation();
  const [records, setRecords] = useState<LearningRecords | null>(null);
  const [materialTitles, setMaterialTitles] = useState<Record<string, string>>({});
  const [error, setError] = useState(false);

  useEffect(() => {
    void listLearningRecords().then(setRecords).catch(() => setError(true));
    void listReadingLibraryMaterials()
      .then(({ materials }) =>
        setMaterialTitles(
          Object.fromEntries(materials.map((material) => [material.material_id, material.title])),
        ),
      )
      .catch(() => {
        // Progress remains usable if the library catalogue is unavailable.
      });
  }, []);

  const progress = records?.progress ?? [];
  const activities = records?.activities ?? [];
  const hasRecords = progress.length > 0 || activities.length > 0;

  return (
    <FeaturePage>
      <PageHeader
        title={t("Reading progress")}
        description={t("How far you have read each material.")}
      />
      {/* This page knows readings only; without the way there, its small
          numbers read as if the learner's courses had not been counted. */}
      <p className="mt-3 text-sm text-[var(--muted-foreground)]">
        {t("What you have mastered in your courses is shown in Personalized learning.")}{" "}
        <Link href={MASTERY_HOME} className="underline underline-offset-4">{t("Open Personalized learning")}</Link>
      </p>
      {error ? (
        <p className="mt-8 text-sm text-red-600">{t("Unable to load learning progress")}</p>
      ) : records === null ? (
        <p className="mt-8 text-sm text-[var(--muted-foreground)]">{t("Loading progress")}</p>
      ) : !hasRecords ? (
        <p className="mt-8 text-sm text-[var(--muted-foreground)]">{t("No learning activity yet")}</p>
      ) : (
        <>
          <div className="mt-6 grid grid-cols-2 gap-3">
            <div className="rounded-md border border-[var(--border)] p-4">
              <span className="block text-xs text-[var(--muted-foreground)]">{t("Materials")}</span>
              <strong className="mt-1 block text-xl">{progress.length}</strong>
            </div>
            {activities.length > 0 && (
              <div className="rounded-md border border-[var(--border)] p-4">
                <span className="block text-xs text-[var(--muted-foreground)]">{t("Exercises while reading")}</span>
                <strong className="mt-1 block text-xl">{activities.length}</strong>
              </div>
            )}
          </div>
          <section className="mt-6">
            <h2 className="text-sm font-semibold">{t("Reading progress")}</h2>
            {progress.length === 0 ? (
              <p className="mt-3 text-sm text-[var(--muted-foreground)]">{t("No reading progress yet")}</p>
            ) : (
              <ul className="mt-3 grid gap-3">
                {progress.map((record) => (
                  <li key={record.material_id} className="rounded-md border border-[var(--border)] p-4">
                    <div className="flex items-center justify-between gap-3">
                      <span className="min-w-0 truncate font-medium">{materialTitles[record.material_id] || record.material_id}</span>
                      <span className="text-xs text-[var(--muted-foreground)]">
                        {percent(record.furthest_percentage)}%
                      </span>
                    </div>
                    <div
                      className="mt-3 h-1.5 overflow-hidden rounded-full bg-[var(--border)]"
                      role="progressbar"
                      aria-valuemin={0}
                      aria-valuemax={100}
                      aria-valuenow={percent(record.furthest_percentage)}
                      aria-label={t("Furthest reading progress")}
                    >
                      <div
                        className="h-full rounded-full bg-[var(--primary)] transition-[width] duration-500"
                        style={{ width: `${Math.min(100, Math.max(0, percent(record.furthest_percentage)))}%` }}
                      />
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </section>
          {activities.length > 0 && (
            <section className="mt-6">
              <h2 className="text-sm font-semibold">{t("Exercises while reading")}</h2>
              <ul className="mt-3 grid gap-3">
                {activities.map((record) => (
                  <li key={record.activity_id} className="rounded-md border border-[var(--border)] p-4">
                    <span className="font-medium">{materialTitles[record.material_id] || record.material_id}</span>
                    <span className="mt-1 block text-xs text-[var(--muted-foreground)]">
                      {t(RESULT_NAMES[record.result_type] ?? "Reading card")} · {new Date(record.created_at * 1000).toLocaleString()}
                    </span>
                  </li>
                ))}
              </ul>
            </section>
          )}
        </>
      )}
    </FeaturePage>
  );
}
