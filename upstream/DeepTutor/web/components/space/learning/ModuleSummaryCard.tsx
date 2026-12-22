"use client";

import { useState } from "react";
import { useTranslation } from "react-i18next";

import type { ModuleSummary } from "@/lib/learning-api";

export function ModuleSummaryCard({
  summary,
  busy = false,
  error = "",
  onContinue,
  onReview,
  onDone,
}: {
  summary: ModuleSummary;
  busy?: boolean;
  error?: string;
  onContinue: () => void;
  onReview: () => void;
  onDone: () => void;
}) {
  const { t, i18n } = useTranslation();
  const [today] = useState(() => new Date());
  if (!summary.complete) return null;
  const risks = summary.retained_risks.slice(0, 3);
  const nextReview = summary.next_review_at ? new Date(summary.next_review_at * 1000) : null;
  const facts = [
    // A module passed without a single miss had nothing to drill.
    summary.micro_total
      ? `${t("Micro drills", { defaultValue: "错点补救" })}: ${summary.micro_covered}/${summary.micro_total}`
      : "",
    nextReview
      ? `${t("Next review", { defaultValue: "下次复习" })}: ${
          nextReview <= today || nextReview.toDateString() === today.toDateString()
            ? t("Today")
            : nextReview.toLocaleDateString(i18n?.language || undefined)
        }`
      : "",
  ].filter(Boolean);
  return (
    <section className="mx-3 mt-3 rounded-xl border border-[var(--border)] bg-[var(--background)] p-4 text-[13px] shadow-sm">
      <div className="flex items-baseline justify-between gap-3">
        <h2 className="text-[14.5px] font-semibold">
          {t("Module complete", { defaultValue: "模块通关" })}: {summary.module_name}
        </h2>
        <span className="text-[12px] text-[var(--muted-foreground)]">
          {summary.mastered_count}/{summary.total_count}
        </span>
      </div>
      {facts.length ? (
        <p className="mt-1 text-[12px] text-[var(--muted-foreground)]">{facts.join(" · ")}</p>
      ) : null}
      {summary.abilities.length ? (
        <div className="mt-3">
          <div className="text-[12px] font-medium">
            {t("You can now", { defaultValue: "你现在能" })}
          </div>
          <ul className="mt-1 list-disc pl-5 text-[12.5px] text-[var(--muted-foreground)]">
            {summary.abilities.map((item) => (
              <li key={item}>{item}</li>
            ))}
          </ul>
        </div>
      ) : null}
      {risks.length ? (
        <div className="mt-2 text-[12px] text-[var(--muted-foreground)]">
          {t("Keep an eye on", { defaultValue: "留意" })}:{" "}
          {risks.map((risk) => risk.name).join(" · ")}
        </div>
      ) : null}
      {summary.bridge_text ? (
        <div className="mt-3 rounded-lg bg-[var(--muted)]/40 p-2.5 text-[12.5px]">
          <div className="font-medium">
            {t("Next module", { defaultValue: "下一模块" })}: {summary.next_module_name}
          </div>
          <p className="mt-1 text-[var(--muted-foreground)]">{summary.bridge_text}</p>
          {summary.next_objectives.length ? (
            <p className="mt-1 text-[12px] text-[var(--muted-foreground)]">
              {summary.next_objectives.join(" · ")}
            </p>
          ) : null}
        </div>
      ) : (
        <div className="mt-3 text-[12.5px] font-medium">
          {t("Route complete", { defaultValue: "路线完成" })}
        </div>
      )}
      {error ? (
        <div className="mt-2 text-[11.5px] text-red-500">
          {t("Module action failed", { defaultValue: "操作失败" })}: {error}
        </div>
      ) : null}
      {busy ? (
        <div className="mt-2 text-[11.5px] text-[var(--muted-foreground)]">
          {t("Available after the current answer finishes", {
            defaultValue: "当前回答结束后可用",
          })}
        </div>
      ) : null}
      <div className="mt-4 flex flex-wrap gap-2">
        {summary.next_module_id ? (
          <button
            type="button"
            onClick={onContinue}
            disabled={busy}
            className="rounded-lg bg-[var(--primary)] px-3 py-1.5 text-[12.5px] font-medium text-white disabled:opacity-40"
          >
            {t("Continue to next module", { defaultValue: "继续下一模块" })}
          </button>
        ) : null}
        <button
          type="button"
          onClick={onReview}
          disabled={busy}
          className="rounded-lg border border-[var(--border)] px-3 py-1.5 text-[12.5px] disabled:opacity-40"
        >
          {t("Review this module", { defaultValue: "回顾本模块错点" })}
        </button>
        <button
          type="button"
          onClick={onDone}
          disabled={busy}
          className="rounded-lg border border-[var(--border)] px-3 py-1.5 text-[12.5px] disabled:opacity-40"
        >
          {t("Stop for today", { defaultValue: "今天到这里" })}
        </button>
      </div>
    </section>
  );
}
