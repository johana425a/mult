"use client";

import { masterySessionRoute, masterySessionsRoute } from "@/lib/learning-routes";

import { useRouter } from "next/navigation";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { ArrowRight, Loader2, MessageCircle, Plus, Radio } from "lucide-react";

import type { TopicSession } from "@/lib/learning-api";
import { plainLine } from "@/lib/message-content";

import { formatRelative, type Translate } from "./format";

export function SessionCamp({
  pathId,
  sessions,
  loading,
  stale = false,
  onRetry,
  zh,
}: {
  pathId: string;
  sessions: TopicSession[];
  loading: boolean;
  /** The last fetch failed; whatever is listed may be out of date. */
  stale?: boolean;
  onRetry?: () => void;
  zh: boolean;
}) {
  const { t } = useTranslation();
  const router = useRouter();
  const [expandedGroups, setExpandedGroups] = useState<Set<string>>(new Set());
  const openStudy = (sessionId?: string) =>
    router.push(
      sessionId
        ? masterySessionRoute(pathId, sessionId)
        : masterySessionsRoute(pathId),
    );

  const groups = Array.from(
    sessions.reduce((map, session) => {
      const key = session.group_id || session.objective_id || session.title || session.session_id;
      const rows = map.get(key) ?? [];
      rows.push(session);
      map.set(key, rows);
      return map;
    }, new Map<string, TopicSession[]>()),
  );
  const displayTitle = (session: TopicSession) => {
    const raw = (session.title || "").trim();
    if (!raw || /^(new conversation|新对话)$/i.test(raw)) {
      return session.objective_id ? t("Untitled session") : t("Historical session");
    }
    return raw;
  };

  return (
    // The one panel that grows without limit: a goal worked over months has
    // dozens of sessions. It takes whatever height is left in the column and
    // scrolls inside, so a long history can never push the rest of the
    // dashboard off screen.
    <aside className="flex min-h-0 flex-col overflow-hidden rounded-xl border border-[var(--border)] bg-[var(--card)] lg:flex-1">
      <div className="relative shrink-0 border-b border-[var(--border)] bg-[var(--secondary)] px-4 py-2.5">
        <div className="relative z-[1] flex items-center justify-between gap-3">
          <div className="flex min-w-0 items-center gap-2">
            <h2 className="text-[12px] font-semibold text-[var(--foreground)]">
              {t("Mastery sessions")}
            </h2>
            {stale && (
              <button
                type="button"
                onClick={onRetry}
                className="text-[11px] text-[var(--muted-foreground)] underline underline-offset-2 transition hover:text-[var(--foreground)]"
              >
                {t("Could not refresh — retry")}
              </button>
            )}
          </div>
          <button
            type="button"
            onClick={() => openStudy()}
            className="flex h-6 w-6 shrink-0 items-center justify-center rounded-md text-[var(--muted-foreground)] transition hover:bg-[var(--muted)] hover:text-[var(--foreground)]"
            aria-label={t("Start a new learning session")}
          >
            <Plus className="h-3.5 w-3.5" />
          </button>
        </div>
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto p-3">
        {loading ? (
          <div className="flex min-h-28 items-center justify-center text-[var(--muted-foreground)]">
            <Loader2 className="h-4 w-4 animate-spin" />
          </div>
        ) : sessions.length === 0 ? (
          <div className="px-3 py-6 text-center">
            <MessageCircle className="mx-auto h-7 w-7 text-[var(--muted-foreground)] opacity-45" />
            <p className="mt-3 text-sm font-medium text-[var(--foreground)]">
              {t("No sessions yet")}
            </p>
            <p className="mx-auto mt-1 max-w-xs text-xs leading-5 text-[var(--muted-foreground)]">
              {t(
                "Start your first session. Later you can resume this thread or begin again from a fresh angle.",
              )}
            </p>
            <button
              type="button"
              onClick={() => openStudy()}
              className="mt-4 inline-flex h-9 items-center gap-2 rounded-xl bg-[var(--primary)] px-3.5 text-xs font-medium text-[var(--primary-foreground)]"
            >
              <Plus className="h-3.5 w-3.5" />
              {t("Begin learning")}
            </button>
          </div>
        ) : (
          <div className="space-y-4">
            {groups.map(([key, rows]) => {
              const head = rows[0];
              const kind =
                head.kind === "review"
                  ? t("Review", { context: "learning" })
                  : head.kind === "study"
                    ? t("Study")
                    : "";
              const expanded = expandedGroups.has(key);
              const visible = expanded ? rows : rows.slice(0, 3);
              return (
                <section key={key} className="space-y-1.5">
                  <div className="flex items-center justify-between px-1 text-[10px] font-medium uppercase tracking-wide text-[var(--muted-foreground)]">
                    <span className="truncate">
                      {displayTitle(head)}
                      {kind ? ` · ${kind}` : ""}
                    </span>
                    <span className="shrink-0">{rows.length}</span>
                  </div>
                  {visible.map((session) => {
                    const running =
                      session.status === "running" || Boolean(session.active_turn_id);
                    return (
                      <button
                        key={session.session_id}
                        type="button"
                        onClick={() => openStudy(session.session_id)}
                        className="group flex w-full items-center gap-3 rounded-xl p-3 text-left transition hover:bg-[var(--accent)]/70"
                      >
                        <span
                          className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-xl ${
                            running
                              ? "bg-[var(--primary)]/10 text-[var(--primary)]"
                              : "bg-[var(--muted)] text-[var(--muted-foreground)]"
                          }`}
                        >
                          {running ? (
                            <Radio className="h-4 w-4 animate-pulse" />
                          ) : (
                            <MessageCircle className="h-4 w-4" />
                          )}
                        </span>
                        <span className="min-w-0 flex-1">
                          <span className="block truncate text-sm font-medium text-[var(--foreground)]">
                            {displayTitle(session)}
                          </span>
                          <span className="mt-0.5 block truncate text-[11px] text-[var(--muted-foreground)]">
                            {running
                              ? t("Tutor is responding")
                              : `${session.message_count} ${t("messages")} · ${formatRelative(session.updated_at, zh)}`}
                          </span>
                          {session.last_message && (
                            <span className="mt-1 block truncate text-[11px] text-[var(--muted-foreground)]/75">
                              {plainLine(session.last_message)}
                            </span>
                          )}
                        </span>
                        <ArrowRight className="h-3.5 w-3.5 shrink-0 text-[var(--muted-foreground)] transition-transform group-hover:translate-x-0.5" />
                      </button>
                    );
                  })}
                  {rows.length > 3 && (
                    <button
                      type="button"
                      onClick={() =>
                        setExpandedGroups((current) => {
                          const next = new Set(current);
                          if (expanded) next.delete(key);
                          else next.add(key);
                          return next;
                        })
                      }
                      className="px-1 text-[11px] text-[var(--muted-foreground)] underline underline-offset-2 hover:text-[var(--foreground)]"
                    >
                      {expanded
                        ? zh
                          ? "收起"
                          : t("Show recent")
                        : `${zh ? "显示全部" : t("Show all")} (${rows.length})`}
                    </button>
                  )}
                </section>
              );
            })}
            <button
              type="button"
              onClick={() => openStudy()}
              className="mt-2 flex w-full items-center justify-center gap-2 rounded-xl border border-dashed border-[var(--border)] py-2.5 text-xs font-medium text-[var(--muted-foreground)] hover:border-[var(--primary)]/40 hover:text-[var(--foreground)]"
            >
              <Plus className="h-3.5 w-3.5" />
              {t("Start from a fresh angle")}
            </button>
          </div>
        )}
      </div>
    </aside>
  );
}
