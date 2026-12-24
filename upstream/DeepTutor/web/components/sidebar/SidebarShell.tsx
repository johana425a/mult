// Modified for DeepSteam on 2026-10-10: visible branding; upstream Apache-2.0 notices retained.
"use client";

import { navigateTask, scopedUrl } from "@/lib/workspace-scope";
import dynamic from "next/dynamic";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type ReactNode,
  type CSSProperties,
} from "react";
import { useAppShell } from "@/context/AppShellContext";
import { PanelLeftClose, PanelLeftOpen } from "lucide-react";
import { useTranslation } from "react-i18next";
import { useChatWorkspaces } from "@/hooks/useChatWorkspaces";
import SessionList from "@/components/SessionList";
import { useSidebarDrawer } from "@/components/layout/AppShell";
import { useDevice } from "@/hooks/useDevice";
import { VersionBadge } from "@/components/sidebar/VersionBadge";
import { WorkspaceSourceStatus } from "@/components/workspaces/WorkspaceSourceStatus";
import type {
  SessionOrganizationPatch,
  SessionSummary,
} from "@/lib/session-api";
import type { MasteryTopicLabel } from "@/lib/learning-api";
import type { ReadingCollectionLabel } from "@/lib/reading-workspace-api";
import type { StudyCourse } from "@/lib/courses-api";
import { useHydratedState } from "@/hooks/useHydratedState";
import { useSidebarResize } from "@/hooks/useSidebarResize";
import { SidebarHome, SidebarNav } from "@/components/sidebar/SidebarNav";
import { SECONDARY_NAV, isNavActive } from "@/components/sidebar/nav-entries";
import Tooltip from "@/shared/ui/Tooltip";
import { SidebarAddWorkspace } from "@/components/sidebar/SidebarAddWorkspace";
import { SessionsNotLoaded } from "@/components/sidebar/SessionsNotLoaded";
import {
  mergeManualOrder,
  readSessionOrder,
  writeSessionOrder,
} from "@/lib/sidebar-layout";

// Session data arrives after mount; defer its organization UI with it so
// every workspace route does not download it as part of the initial shell.
const OrganizedSessionList = dynamic(
  () => import("@/components/courses/OrganizedSessionList"),
  {
    ssr: false,
    loading: () => (
      <div aria-busy="true" className="space-y-1.5 px-2 py-1">
        {[1, 2, 3].map((i) => (
          <div
            key={i}
            className="h-4 w-3/4 animate-pulse rounded bg-muted/40"
          />
        ))}
      </div>
    ),
  },
);

// Navigation between route groups or workspaces mounts a new column. The list
// must stay where the reader left it, so its offset outlives the component.
let retainedScrollTop = 0;

interface SidebarShellProps {
  sessions?: SessionSummary[];
  activeSessionId?: string | null;
  /** Conversations the caller is streaming right now; they sort to the top. */
  liveSessionIds?: ReadonlySet<string>;
  loadingSessions?: boolean;
  /** The last read of the conversations failed; what is shown may be old. */
  sessionsFailed?: boolean;
  onReloadSessions?: () => Promise<void>;
  showSessions?: boolean;
  /** Clicking the Chat nav item resets to a fresh session via this handler. */
  onNewChat?: () => void;
  onNewWorkspaceChat?: (workspaceId: string) => void;
  workspaceRefreshToken?: number;
  onSelectSession?: (sessionId: string) => void | Promise<void>;
  onRenameSession?: (sessionId: string, title: string) => void | Promise<void>;
  onDeleteSession?: (sessionId: string) => void | Promise<void>;
  courses?: StudyCourse[];
  /** Topic labels for grouping mastery study conversations under their path. */
  masteryTopics?: MasteryTopicLabel[];
  /** Collection labels for grouping reading conversations under their shelf. */
  readingCollections?: ReadingCollectionLabel[];
  onOrganizeSession?: (
    sessionId: string,
    patch: SessionOrganizationPatch,
  ) => void | Promise<void>;
  /**
   * Footer content rendered below the nav. Pass a render function to receive
   * the current ``collapsed`` state so footer items (e.g. Admin / Sign out) can
   * switch to their icon-only variant when the rail is collapsed.
   */
  footerSlot?: ReactNode | ((collapsed: boolean) => ReactNode);
}

export function SidebarShell({
  sessions = [],
  activeSessionId = null,
  liveSessionIds,
  loadingSessions = false,
  sessionsFailed = false,
  onReloadSessions,
  showSessions = false,
  onNewChat,
  onNewWorkspaceChat,
  onSelectSession,
  onRenameSession,
  onDeleteSession,
  masteryTopics = [],
  readingCollections = [],
  onOrganizeSession,
  footerSlot,
}: SidebarShellProps) {
  const pathname = usePathname();
  const router = useRouter();
  const { t } = useTranslation();
  const { sidebarCollapsed, setSidebarCollapsed } = useAppShell();
  const { isMobile } = useDevice();
  const drawer = useSidebarDrawer();
  const recentsScrollRef = useRef<HTMLDivElement>(null);
  // Set by the toggle, never by mounting: only a deliberate toggle may move.
  const [toggled, setToggled] = useState(false);
  const setCollapsed = (next: boolean) => {
    setToggled(true);
    setSidebarCollapsed(next);
  };
  // One load for the whole column: the workspace groups head their own
  // section with it and the row menus offer it as a move destination.
  const { workspaces } = useChatWorkspaces();

  // Inside the mobile drawer the icon-only rail is pointless — the panel is
  // already hidden when you don't want it, so it always opens fully expanded
  // regardless of the persisted desktop preference.
  const collapsed = sidebarCollapsed && !isMobile;
  const resize = useSidebarResize(collapsed || isMobile);

  /** Dismiss the drawer on nav clicks that actually navigate in-place. */
  const closeDrawerOnNav = (event: React.MouseEvent) => {
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.button === 1)
      return;
    drawer?.close();
  };

  const renderedFooter =
    typeof footerSlot === "function" ? footerSlot(collapsed) : footerSlot;
  // The order the learner dragged the history region into — conversation ids
  // and group ids in one list, since the two are peers there. Like the
  // collapse preference above it is per-machine view state, hydrated after
  // mount.
  const [sessionOrder, setSessionOrder] = useHydratedState<string[]>(
    readSessionOrder,
    [],
  );

  useLayoutEffect(() => {
    if (!collapsed && recentsScrollRef.current)
      recentsScrollRef.current.scrollTop = retainedScrollTop;
  }, [collapsed]);

  // A drag only ever speaks for the entries on screen, so it is merged into
  // the stored order rather than replacing it.
  const handleReorderSessions = useCallback((nextIds: string[]) => {
    const merged = mergeManualOrder(readSessionOrder(), nextIds);
    setSessionOrder(merged);
    writeSessionOrder(merged);
  }, [setSessionOrder]);

  const handleResetSessionOrder = useCallback(() => {
    setSessionOrder([]);
    writeSessionOrder([]);
  }, [setSessionOrder]);

  const startNewChat = () => {
    drawer?.close();
    onNewChat?.();
    navigateTask("/chat", router.push);
  };
  const newChatRef = useRef(startNewChat);
  useEffect(() => {
    newChatRef.current = startNewChat;
  });
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (!(event.ctrlKey || event.metaKey) || event.shiftKey || event.altKey || event.key.toLowerCase() !== "n") return;
      event.preventDefault();
      newChatRef.current();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const handleHomeClick = (event: React.MouseEvent) => {
    // Always reset to a fresh session (mirrors the old "New Chat" affordance);
    // let modifier-clicks fall through to default Link behavior so middle-click
    // open-in-new-tab still works.
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.button === 1)
      return;
    event.preventDefault();
    startNewChat();
  };

  // Everything the learner has, minus the archived and minus the tutor threads
  // that render nested under the conversation that spawned them.
  //
  // Keep the complete index here. OrganizedSessionList limits the initial
  // rendering and exposes older conversations through Show more.
  const visibleSessions = sessions.filter(
    (session) =>
      !session.preferences?.archived && !session.preferences?.parent_session_id,
  );

  /* ---- Collapsed state ---- */
  if (collapsed) {
    return (
      <aside data-app-sidebar className="ds-sidebar group/sb relative h-dvh w-[60px] shrink-0 bg-[var(--secondary)]">
        <div className="h-full overflow-hidden">
          <div key="rail" data-toggled={toggled || undefined} className="ds-sidebar-pane flex h-full w-[60px] flex-col items-center py-3">
            {/* Header: logo + collapse toggle (toggle replaces logo on hover) */}
            <div className="relative mb-2 flex h-9 w-9 items-center justify-center">
              <Link
                href={scopedUrl("/")}
                prefetch={false}
                aria-label="DeepSteam"
                className="flex items-center justify-center transition-opacity duration-150 group-hover/sb:opacity-0"
              >
                {/* Static brand SVG: next/image passes SVGs through unoptimized, so its runtime adds nothing here. */}
                {/* eslint-disable-next-line @next/next/no-img-element */}
                <img
                  src="/deepsteam-mark.svg"
                  alt="DeepSteam"
                  width={22}
                  height={22}
                  decoding="async"
                  className="h-[22px] w-[22px] rounded-md"
                />
              </Link>
              <button
                onClick={() => setCollapsed(false)}
                className="absolute inset-0 flex items-center justify-center rounded-lg text-[var(--muted-foreground)] opacity-0 transition-all duration-150 hover:bg-background/60 hover:text-[var(--foreground)] group-hover/sb:opacity-100"
                aria-label={t("Expand sidebar")}
              >
                <PanelLeftOpen size={16} />
              </button>
            </div>

            <SidebarHome collapsed onHomeClick={handleHomeClick} />
            <SidebarAddWorkspace variant="rail" />
            <div className="min-h-0 w-full flex-1 overflow-y-auto overscroll-contain">
              <SidebarNav
                collapsed
                onHomeClick={handleHomeClick}
                onNavigate={closeDrawerOnNav}
              />
            </div>

            {/* Secondary nav + footer */}
            <div className="flex w-full shrink-0 flex-col items-center gap-1 px-1.5">
              <div className="my-1 h-px w-7 bg-border/40" />
              {SECONDARY_NAV.map((item) => {
                const active = isNavActive(pathname, item.href);
                return (
                  <Tooltip key={item.href} label={t(item.label) as string} side="right">
                    <Link
                      href={scopedUrl(item.href)}
                      prefetch={false}
                      aria-label={t(item.label) as string}
                      className={`relative flex h-9 w-9 items-center justify-center rounded-xl transition-all duration-150 ${
                        active
                          ? "bg-[var(--accent)] text-[var(--foreground)] shadow-sm"
                          : "text-foreground/85 hover:bg-background/60 hover:text-[var(--foreground)]"
                      }`}
                    >
                      <item.icon size={18} strokeWidth={active ? 2 : 1.6} />
                    </Link>
                  </Tooltip>
                );
              })}
              {renderedFooter}
              <VersionBadge compact onNavigate={closeDrawerOnNav} />
            </div>
          </div>
        </div>
      </aside>
    );
  }

  /* ---- Expanded state ---- */
  return (
    <aside
      data-app-sidebar
      style={{ "--sidebar-width": `${resize.width}px` } as CSSProperties}
      data-resizing={resize.resizing || undefined}
      className="ds-sidebar relative h-dvh w-[var(--sidebar-width)] max-w-[45vw] shrink-0 bg-[var(--secondary)] max-md:w-[220px] max-md:max-w-[85vw]"
    >
      {/* The pane keeps its final width while the column around it moves, so
          labels are revealed instead of being re-wrapped on every frame. */}
      <div className="h-full overflow-hidden">
        <div key="full" data-toggled={toggled || undefined} className="ds-sidebar-pane flex h-full w-[var(--sidebar-width)] max-w-[45vw] flex-col max-md:w-[220px] max-md:max-w-[85vw]">
          {/* Header: logo + collapse toggle */}
          <div className="flex h-[52px] shrink-0 items-center justify-between px-4">
            <Link href={scopedUrl("/")} prefetch={false} className="group flex items-center gap-1.5">
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img
                src="/deepsteam-wordmark.svg"
                alt="DeepSteam"
                width={320}
                height={64}
                decoding="async"
                fetchPriority="high"
                className="h-[30px] w-[150px] object-contain transition-transform duration-200 group-hover:scale-105 dark:hidden"
              />
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img
                src="/deepsteam-wordmark-light.svg"
                alt="DeepSteam"
                width={320}
                height={64}
                decoding="async"
                fetchPriority="high"
                className="hidden h-[30px] w-[150px] object-contain transition-transform duration-200 group-hover:scale-105 dark:block"
              />
            </Link>
            {/* The rail is a desktop affordance; in the drawer the scrim and the
                top-bar toggle already own "make this go away". */}
            <button
              onClick={() => setCollapsed(true)}
              className="rounded-md p-1 text-[var(--muted-foreground)] transition-colors hover:text-[var(--foreground)] max-md:hidden"
              aria-label={t("Collapse sidebar")}
            >
              <PanelLeftClose size={15} />
            </button>
          </div>

          <SidebarHome onHomeClick={handleHomeClick} />
          <div className="px-2 pb-1"><WorkspaceSourceStatus compact /></div>

          {/* Modules and conversations share one scroll region below Home. */}
          <div
            ref={recentsScrollRef}
            onScroll={(event) => {
              retainedScrollTop = event.currentTarget.scrollTop;
            }}
            className="min-h-0 flex-1 overflow-y-auto overscroll-contain pb-2"
          >
            <SidebarNav
              scrollRef={recentsScrollRef}
              collapsed={false}
              onHomeClick={handleHomeClick}
              onNavigate={closeDrawerOnNav}
            />

            {/* Conversation history follows the module entries in the same scroller. */}
            {showSessions &&
            onSelectSession &&
            onRenameSession &&
            onDeleteSession ? (
              <section className="mt-3 px-2 pt-0.5">
                {onOrganizeSession
                  ? <SidebarAddWorkspace variant="header" />
                  : <div className="mb-2 px-2 text-xs text-[var(--muted-foreground)]">{t("Recent")}</div>}
                {sessionsFailed && !sessions.length ? (
                  <SessionsNotLoaded onReload={onReloadSessions} />
                ) : loadingSessions ? (
                  <SessionList
                    sessions={[]}
                    activeSessionId={activeSessionId}
                    loading
                    onSelect={onSelectSession}
                    onRename={onRenameSession}
                    onDelete={onDeleteSession}
                    compact
                  />
                ) : onOrganizeSession ? (
                  <OrganizedSessionList
                    sessions={visibleSessions}
                    // Course grouping temporarily hidden pending further product
                    // work; passing [] keeps the list flat without touching the
                    // course data callers still fetch.
                    courses={[]}
                    workspaces={workspaces}
                    groupWorkspaces
                    onNewWorkspaceChat={onNewWorkspaceChat}
                    masteryTopics={masteryTopics}
                    readingCollections={readingCollections}
                    activeSessionId={activeSessionId}
                    liveSessionIds={liveSessionIds}
                    manualOrder={sessionOrder}
                    onReorder={handleReorderSessions}
                    onResetOrder={handleResetSessionOrder}
                    scrollRef={recentsScrollRef}
                    onSelect={(sessionId) => {
                      drawer?.close();
                      return onSelectSession(sessionId);
                    }}
                    onRename={onRenameSession}
                    onDelete={onDeleteSession}
                    onOrganize={onOrganizeSession}
                  />
                ) : (
                  <SessionList
                    sessions={visibleSessions}
                    activeSessionId={activeSessionId}
                    onSelect={(sessionId) => {
                      drawer?.close();
                      return onSelectSession(sessionId);
                    }}
                    onRename={onRenameSession}
                    onDelete={onDeleteSession}
                    compact
                  />
                )}
              </section>
            ) : null}
          </div>

          {/* Secondary nav + footer */}
          <div className="shrink-0 border-t border-border/40 px-2 py-2">
            {renderedFooter}
            <div className="flex items-center gap-1">
              {SECONDARY_NAV.map((item) => {
                const active = isNavActive(pathname, item.href);
                return (
                  <Link
                    key={item.href}
                    href={scopedUrl(item.href)}
                    prefetch={false}
                    onClick={closeDrawerOnNav}
                    className={`flex min-h-8 min-w-0 flex-1 items-center gap-2 rounded-md px-2.5 py-1.5 text-[13px] transition-colors ${
                      active
                        ? "bg-[var(--accent)] font-medium text-[var(--foreground)]"
                        : "text-foreground/85 hover:bg-background/60 hover:text-[var(--foreground)]"
                    }`}
                  >
                    <item.icon size={15} strokeWidth={active ? 1.9 : 1.6} />
                    <span>{t(item.label)}</span>
                  </Link>
                );
              })}
              <VersionBadge onNavigate={closeDrawerOnNav} />
            </div>
          </div>
        </div>
      </div>
      {!isMobile && (
        <div
          role="separator"
          aria-label={t("Resize sidebar")}
          aria-orientation="vertical"
          aria-valuemin={resize.min}
          aria-valuemax={resize.max}
          aria-valuenow={resize.width}
          tabIndex={0}
          {...resize.handleProps}
          className="group/resize absolute inset-y-0 -right-1 z-30 w-2 touch-none cursor-col-resize outline-none max-md:hidden"
        >
          <div
            className={`mx-auto h-full w-0.5 transition-colors group-hover/resize:bg-[var(--ring)] group-focus-visible/resize:bg-[var(--ring)] ${resize.resizing ? "bg-[var(--ring)]" : "bg-transparent"}`}
          />
        </div>
      )}
    </aside>
  );
}
