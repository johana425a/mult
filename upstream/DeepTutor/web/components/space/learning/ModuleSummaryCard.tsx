"use client";

import { useTranslation } from "react-i18next";

import type { ModuleSummary } from "@/lib/learning-api";

export function ModuleSummaryCard({
  summary,
  onContinue,
  onReview,
  onDone,
}: {
  summary: ModuleSummary;
  onContinue: () => void;
  onReview: () => void;
  onDone: () => void;
}) {
  const { t } = useTranslation();
  if (!summary.complete) return null;
  const risks = summary.retained_risks.slice(0, 3);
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
      <p className="mt-1 text-[12px] text-[var(--muted-foreground)]">
        {t("Micro drills", { defaultValue: "错点补救" })}: {summary.micro_covered}/{summary.micro_total}
        {summary.next_review_at
          ? ` 路 ${t("Next review", { defaultValue: "下次复习" })}: ${new Date(summary.next_review_at * 1000).toLocaleDateString()}`
          : ""}
      </p>
      {summary.abilities.length ? (
        <div className="mt-3">
          <div className="text-[12px] font-medium">{t("You can now", { defaultValue: "你现在能" })}</div>
          <ul className="mt-1 list-disc pl-5 text-[12.5px] text-[var(--muted-foreground)]">
            {summary.abilities.map((item) => (
              <li key={item}>{item}</li>
            ))}
          </ul>
        </div>
      ) : null}
      {risks.length ? (
        <div className="mt-2 text-[12px] text-[var(--muted-foreground)]">
          {t("Keep an eye on", { defaultValue: "留意" })}: {risks.map((risk) => risk.name).join(" 路 ")}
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
              {summary.next_objectives.join(" 路 ")}
            </p>
          ) : null}
        </div>
      ) : (
        <div className="mt-3 text-[12.5px] font-medium">{t("Route complete", { defaultValue: "路线完成" })}</div>
      )}
      <div className="mt-4 flex flex-wrap gap-2">
        {summary.next_module_id ? (
          <button
            type="button"
            onClick={onContinue}
            className="rounded-lg bg-[var(--primary)] px-3 py-1.5 text-[12.5px] font-medium text-white"
          >
            {t("Continue to next module", { defaultValue: "继续下一模块" })}
          </button>
        ) : null}
        <button
          type="button"
          onClick={onReview}
          className="rounded-lg border border-[var(--border)] px-3 py-1.5 text-[12.5px]"
        >
          {t("Review this module", { defaultValue: "回顾本模块错点" })}
        </button>
        <button
          type="button"
          onClick={onDone}
          className="rounded-lg border border-[var(--border)] px-3 py-1.5 text-[12.5px]"
        >
          {t("Stop for today", { defaultValue: "今天到这里" })}
        </button>
      </div>
    </section>
  );
}

