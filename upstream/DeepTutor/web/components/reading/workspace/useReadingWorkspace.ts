"use client";

import { calmActionError } from "@/lib/learner-copy";
import { readingCollectionRoute, readingSessionRoute } from "@/lib/learning-routes";

import { useRouter } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { useReading } from "@/context/ReadingContext";
import { useChatStateAdapter } from "@/features/chat/ChatStateAdapter";
import { courseSessionConfiguration } from "@/lib/course-session-scope";
import { readingSendBlock } from "@/lib/reading-send-block";
import { SESSION_LOAD_TIMEOUT_MS, sessionSubmissionBlocked } from "@/lib/session-load";
import {
  addBookmark,
  deleteBookmark,
  getReadingTranscript,
  listBookmarks,
  type ReadingBookmark,
} from "@/lib/reading-api";
import {
  READER_ACTION_EVENT,
  type ReaderActionPayload,
} from "@/lib/reading-reader-action";
import { setReadingWorkspace } from "@/lib/reading-turn-state";
import { READING_WORKSPACE_MODE } from "@/lib/workspace-mode";
import {
  activateReadingMaterial,
  generateMasteryPathFromReading,
  getReadingWorkspace,
  listReadingConversations,
  organizeReadingNotes,
  removeReadingWorkspaceMaterial,
  updateReadingWorkspace,
  type OrganizedReadingNotes,
  type ReadingConversation,
  type ReadingLibraryMaterial,
  type ReadingWorkspace,
} from "@/lib/reading-workspace-api";
import type { TranscriptRow } from "./types";
import { useCitedDocument } from "./useCitedDocument";

/**
 * Everything the reading workspace needs from the network, in one place.
 *
 * The page component owns only what the reader touches directly — selection,
 * composer text, which panels are open. Hydration, polling, conversation
 * bootstrapping and the source lifecycle live here so the view stays readable
 * and each effect has one obvious owner.
 */
/** Stable empty list, so a material with no bookmarks is not a new array
 *  identity on every render. */
const NO_BOOKMARKS: ReadingBookmark[] = [];

export function useReadingWorkspace(
  workspaceId: string,
  sessionIdParam: string | null,
  courseId = "",
) {
  const router = useRouter();
  const { t } = useTranslation();
  const { material: openedMaterial, annotations: openedAnnotations, loading: openingMaterial,
    openMaterial, closeMaterial, reportViewport } = useReading();
  const {
    state,
    configureSession,
    loadSession,
    newSession,
  } = useChatStateAdapter();

  const [workspace, showWorkspace] = useState<ReadingWorkspace | null>(null);
  // Counts what the learner changed here. A list that was asked for before
  // such a change is older than the screen and must not undo it.
  const changesRef = useRef(0);
  const setWorkspace = useCallback((next: ReadingWorkspace) => {
    changesRef.current += 1;
    showWorkspace(next);
  }, []);
  const [conversations, setConversations] = useState<ReadingConversation[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [activeLocator, setActiveLocator] = useState(1);
  const [loadedTranscript, setLoadedTranscript] = useState<{
    materialId: string; rows: TranscriptRow[];
  }>({ materialId: "", rows: [] });
  const [organizedNotes, setOrganizedNotes] =
    useState<OrganizedReadingNotes | null>(null);
  const sessionBootRef = useRef("");
  const sessionControllerRef = useRef<AbortController | null>(null);
  const [sessionError, setSessionError] = useState(false);
  const [sessionRetry, setSessionRetry] = useState(0);
  const [sessionReadyKey, setSessionReadyKey] = useState("");
  const sessionBootKey = `${workspaceId}:${sessionIdParam ?? "new"}:${courseId.trim()}`;
  const transcriptRequestRef = useRef(0);
  const retrySession = useCallback(() => {
    sessionBootRef.current = "";
    setSessionError(false);
    setSessionRetry((value) => value + 1);
  }, []);

  const refresh = useCallback(async () => {
    const changes = changesRef.current;
    const result = await getReadingWorkspace(workspaceId);
    const sessionRows = await listReadingConversations(workspaceId);
    if (changes === changesRef.current) showWorkspace(result.workspace);
    setConversations(sessionRows);
    return { workspace: result.workspace, sessions: sessionRows };
  }, [workspaceId]);

  useEffect(() => {
    let cancelled = false;
    // The async refresh owns the initial network hydration for this route.
    void refresh()
      .catch((caught) => {
        if (!cancelled)
          setError(
            calmActionError(caught, "open"),
          );
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [refresh, t]);

  useEffect(() => {
    setReadingWorkspace(workspaceId);
    return () => {
      sessionBootRef.current = "";
      sessionControllerRef.current?.abort();
      setReadingWorkspace(null);
      closeMaterial();
    };
  }, [closeMaterial, workspaceId]);

  const sessionConfiguration = useMemo(
    () => ({ workspaceMode: READING_WORKSPACE_MODE }),
    [],
  );

  const activeTab = useMemo(
    () =>
      workspace?.tabs.find(
        (tab) => tab.material.material_id === workspace.active_material_id,
      ) ??
      workspace?.tabs[0] ??
      null,
    [workspace],
  );

  // The selected tab changes before its detail request finishes. Never pair a
  // new video's player with the previous video's locators, notes or transcript.
  const material = openedMaterial?.material_id === activeTab?.material.material_id
    ? openedMaterial : null;
  const annotations = material ? openedAnnotations : [];
  const transcript = material && loadedTranscript.materialId === material.material_id
    ? loadedTranscript.rows : [];
  const submissionBlocked = readingSendBlock({
    conversationOpen: !loading && Boolean(workspace) && sessionReadyKey === sessionBootKey &&
      !sessionSubmissionBlocked(sessionIdParam, state.sessionId, false, false),
    status: activeTab?.material.status,
    opening: openingMaterial,
    open: Boolean(material),
  });

  // By id and status, not by the tab object: every refresh of the collection
  // brings new objects, and opening the document again takes the page away
  // from someone who is reading it.
  const activeId = activeTab?.material.material_id ?? "";
  const activeReady = activeTab?.material.status === "ready";
  const openedId = openedMaterial?.material_id ?? "";
  const openedIdRef = useRef("");
  useEffect(() => {
    openedIdRef.current = openedId;
  }, [openedId]);
  useEffect(() => {
    if (!activeId || !activeReady) {
      closeMaterial();
      return;
    }
    if (openedIdRef.current === activeId) return;
    // Let ReadingContext own the request from its first tick. Prefetching the
    // detail here left `loading` false until that fetch completed, so the
    // reader briefly rendered its unavailable state between workspace and
    // material hydration (most visibly in Safari).
    void openMaterial(activeId);
  }, [activeId, activeReady, closeMaterial, openMaterial]);

  // The reader opens other documents of the collection by itself: back and
  // forward, a citation, the place where this conversation was left. The tab
  // follows, or the conversation would wait for a document nobody will open.
  const followedIdRef = useRef("");
  useEffect(() => {
    if (followedIdRef.current === openedId) return;
    followedIdRef.current = openedId;
    if (!openedId || openedId === activeId) return;
    if (!workspace?.tabs.some((tab) => tab.material.material_id === openedId)) return;
    void activateReadingMaterial(workspace.workspace_id, openedId)
      .then(setWorkspace)
      .catch((caught) => setNotice(calmActionError(caught, "open")));
  }, [activeId, openedId, setWorkspace, workspace]);

  // Poll while anything is still being processed, backing off as the wait
  // grows. A flat 2.5s forever means a source wedged in "processing" quietly
  // hammers the API for as long as the tab stays open. Each finished or added
  // source starts the pace anew.
  const waitingFor = (workspace?.tabs ?? [])
    .filter(({ material: { status } }) => status === "processing" || status === "queued")
    .map((tab) => tab.material.material_id)
    .join(" ");
  useEffect(() => {
    if (!waitingFor) return;
    let attempt = 0;
    let timer = 0;
    let stopped = false;
    const wait = () => {
      if (stopped) return;
      timer = window.setTimeout(() => {
        attempt += 1;
        // A failed look is not news: the next one follows.
        void refresh().catch(() => {}).finally(wait);
      }, Math.min(2500 * 2 ** Math.floor(attempt / 4), 30_000));
    };
    wait();
    return () => {
      stopped = true;
      window.clearTimeout(timer);
    };
  }, [refresh, waitingFor]);

  useEffect(() => {
    if (!workspace || loading) return;
    const bootKey = sessionBootKey;
    if (sessionBootRef.current === bootKey) return;
    sessionBootRef.current = bootKey;
    sessionControllerRef.current?.abort();
    setSessionError(false);

    // The URL catching up with the session the first turn just created is not
    // a request to open a different conversation — the transcript on screen
    // already IS that conversation. Reloading it here would swap a streaming
    // answer for whatever partial row the backend has written so far.
    if (sessionIdParam && sessionIdParam === state.sessionId) {
      setSessionReadyKey(bootKey);
      return;
    }

    void (async () => {
      const controller = new AbortController();
      sessionControllerRef.current = controller;
      const timeout = window.setTimeout(() => controller.abort(), SESSION_LOAD_TIMEOUT_MS);
      try {
        // The URL is the truth about which conversation is open, the same
        // rule /chat follows: `/reading/<ws>/sessions/<id>` opens that conversation,
        // `/reading/<ws>` is a *new* one. This used to reopen the most recent
        // conversation instead, so arriving from the library — which links to
        // the bare collection URL — dropped the reader into an old transcript
        // they had not asked for.
        //
        // A conversation with nothing in it is a local draft, never a row:
        // the backend attaches the session to this workspace when the first
        // turn runs (see `turn_runtime`), so opening a collection and walking
        // away no longer litters it with empty conversations.
        const scopedSessionConfiguration = courseSessionConfiguration(
          sessionConfiguration,
          courseId,
        );
        if (sessionIdParam) {
          await loadSession(sessionIdParam, { signal: controller.signal });
          if (sessionBootRef.current !== bootKey) return;
          if (controller.signal.aborted) throw new Error("Session restore interrupted");
          configureSession(scopedSessionConfiguration, sessionIdParam);
        } else {
          newSession({ ...scopedSessionConfiguration, capability: null });
        }
        if (sessionBootRef.current === bootKey) setSessionReadyKey(bootKey);
      } catch (caught) {
        if (sessionBootRef.current !== bootKey) return;
        setSessionError(true);
      } finally {
        window.clearTimeout(timeout);
      }
    })();
  }, [
    configureSession,
    courseId,
    loadSession,
    loading,
    newSession,
    sessionIdParam,
    sessionBootKey,
    sessionRetry,
    sessionConfiguration,
    state.sessionId,
    t,
    workspace,
    workspaceId,
  ]);

  useEffect(() => {
    const requestId = ++transcriptRequestRef.current;
    if (!material || material.unit !== "segment") return;
    // One request for the whole transcript. Segments follow the speaker's
    // sentences, so a lecture has hundreds of them and fetching each on its own
    // meant hundreds of round trips before the panel could draw anything.
    void getReadingTranscript(material.material_id)
      .then((payload) => {
        if (transcriptRequestRef.current !== requestId) return;
        const rows: TranscriptRow[] = payload.segments
          .filter(
            (row) => row.text !== "[Transcript unavailable for this video.]",
          )
          .map((row) => ({
            locator: row.locator,
            title: row.title || `${row.locator}`,
            text: row.text,
            sourceHref: row.source_href,
          }));
        setLoadedTranscript({ materialId: material.material_id, rows });
      })
      .catch(() => {
        if (transcriptRequestRef.current !== requestId) return;
        setLoadedTranscript({ materialId: material.material_id, rows: [] });
        setNotice(t("This transcript could not be loaded."));
      });
    return () => { transcriptRequestRef.current += 1; };
  }, [material, t]);

  const activeConversation = useMemo(
    () =>
      conversations.find((row) => row.session_id === state.sessionId) ??
      conversations.find((row) => row.session_id === sessionIdParam) ??
      null,
    [conversations, sessionIdParam, state.sessionId],
  );

  const linkedSessionIds = useMemo(
    () => activeConversation?.linked_session_ids ?? [],
    [activeConversation],
  );

  /* ── Bookmarks ────────────────────────────────────────────────────────
     Kept here rather than inside the reader because two surfaces read them:
     the reader's own toolbar (is *this* page kept?) and the outline panel
     (the list, and jumping to one). Two copies would drift the moment either
     one added a bookmark. */
  const materialId = material?.material_id ?? "";
  const [loadedBookmarks, setLoadedBookmarks] = useState<{
    materialId: string;
    rows: ReadingBookmark[];
  }>({ materialId: "", rows: [] });
  // Derived rather than stored: switching material has to drop the previous
  // one's bookmarks in the same render it switches, and an effect that called
  // setState to clear them would both show the wrong list for a frame and
  // trip the compiler's set-state-in-effect rule.
  const bookmarks =
    loadedBookmarks.materialId === materialId
      ? loadedBookmarks.rows
      : NO_BOOKMARKS;

  useEffect(() => {
    if (!materialId) return;
    let cancelled = false;
    void listBookmarks(materialId)
      .then((rows) => {
        if (!cancelled) setLoadedBookmarks({ materialId, rows });
      })
      .catch(() => {
        if (!cancelled) setLoadedBookmarks({ materialId, rows: [] });
      });
    return () => {
      cancelled = true;
    };
  }, [materialId]);

  // One control, both directions: the toolbar button reads "is this page
  // kept?" off the same list it writes to, so pressing it again removes what
  // the last press added.
  const toggleBookmark = useCallback(
    async (locator: number, label = "") => {
      if (!materialId) return;
      const existing = bookmarks.find((row) => row.locator === locator);
      try {
        if (existing) {
          await deleteBookmark(materialId, existing.bookmark_id);
        } else {
          await addBookmark(materialId, locator, label);
        }
        setLoadedBookmarks({
          materialId,
          rows: await listBookmarks(materialId),
        });
      } catch (caught) {
        setNotice(
          calmActionError(caught, "save"),
        );
      }
    },
    [bookmarks, materialId, t],
  );

  const removeBookmark = useCallback(
    async (bookmarkId: string) => {
      if (!materialId) return;
      try {
        await deleteBookmark(materialId, bookmarkId);
        setLoadedBookmarks({
          materialId,
          rows: await listBookmarks(materialId),
        });
      } catch (caught) {
        setNotice(
          calmActionError(caught, "delete"),
        );
      }
    },
    [materialId, t],
  );

  const switchMaterial = useCallback(
    async (candidate: ReadingLibraryMaterial) => {
      if (!workspace) return;
      if (candidate.material_id === workspace.active_material_id) {
        // Its tab is chosen, but another document is on screen or none is.
        if (candidate.status === "ready" && openedId !== candidate.material_id)
          void openMaterial(candidate.material_id);
        return;
      }
      try {
        const updated = await activateReadingMaterial(
          workspace.workspace_id,
          candidate.material_id,
        );
        setWorkspace(updated);
        setActiveLocator(1);
        reportViewport({ locator: 1, selection: "" });
      } catch (caught) {
        // Without this the tab click is a no-op with no explanation, which is
        // indistinguishable from the click not registering at all.
        setNotice(
          calmActionError(caught, "open"),
        );
      }
    },
    [openMaterial, openedId, reportViewport, setWorkspace, workspace],
  );

  useEffect(() => {
    const onReaderAction = (event: Event) => {
      const detail = (event as CustomEvent<ReaderActionPayload>).detail;
      if (detail?.reader_action !== "switch_tab" || !detail.material_id) return;
      const candidate = workspace?.tabs.find(
        (tab) => tab.material.material_id === detail.material_id,
      )?.material;
      if (candidate) void switchMaterial(candidate);
    };
    window.addEventListener(READER_ACTION_EVENT, onReaderAction);
    return () =>
      window.removeEventListener(READER_ACTION_EVENT, onReaderAction);
  }, [switchMaterial, workspace?.tabs]);
  useCitedDocument(workspace, activeId, switchMaterial);

  const removeMaterial = useCallback(
    async (candidate: ReadingLibraryMaterial) => {
      if (!workspace) return;
      setWorkspace(
        await removeReadingWorkspaceMaterial(
          workspace.workspace_id,
          candidate.material_id,
        ),
      );
    },
    [setWorkspace, workspace],
  );

  // The same gesture /chat's "new chat" makes: reset to a local draft and
  // navigate to the URL that *means* "new". No row is written until the
  // learner actually says something, and the title is then the one the model
  // writes from that first turn rather than a placeholder every conversation
  // shares.
  //
  // Deliberately does not cancel the streaming turn. It used to, copying
  // /chat — and copying its bug: the turn being cancelled belongs to the
  // conversation being navigated *away* from, so starting a new one killed
  // the previous answer mid-flight.
  const newConversation = useCallback(() => {
    if (!workspace) return;
    newSession({ ...sessionConfiguration, capability: null });
    router.push(readingCollectionRoute(workspace.workspace_id));
  }, [
    newSession,
    router,
    sessionConfiguration,
    workspace,
  ]);

  // When the first turn assigns a session id, put it in the URL and let the
  // conversation menu see the row the backend just attached. Without it a
  // draft conversation would stay on the bare collection URL and a refresh
  // would silently start over.
  //
  // The URL is written with the native history API rather than `router.replace`
  // on purpose. `/reading/<ws>` and `/reading/<ws>/sessions/<id>` are different
  // route matches, and App Router treats moving between them — even within one
  // catch-all segment, which was tried — as a navigation: it unmounted the
  // whole workspace and mounted it again mid-answer. Measured, that meant the
  // reader's subtree left the DOM, "Opening collection…" painted for a frame,
  // the material was re-fetched and the page the learner was on reset to 1.
  // Asking the first question of a conversation blinked the entire screen.
  //
  // Nothing about that navigation was real: the learner stayed exactly where
  // they were and the conversation they are watching stream is the one being
  // named. So the address bar is corrected in place and `usePathname` — which
  // does follow the native API — keeps `sessionIdParam` honest for refreshes,
  // links and the back button.
  useEffect(() => {
    if (!state.sessionId || sessionIdParam) return;
    window.history.replaceState(
      null,
      "",
      readingSessionRoute(workspaceId, state.sessionId),
    );
    void listReadingConversations(workspaceId)
      .then(setConversations)
      .catch(() => {});
  }, [sessionIdParam, state.sessionId, workspaceId]);

  const organizeNotes = useCallback(async () => {
    if (!workspace) return;
    try {
      setNotice(t("Organizing notes…"));
      const notes = await organizeReadingNotes(workspace.workspace_id);
      setOrganizedNotes(notes);
      setNotice(t("Notes organized, each one citing where it came from."));
    } catch (caught) {
      setNotice(
        calmActionError(caught, "generate"),
      );
    }
  }, [t, workspace]);

  const buildMasteryPath = useCallback(
    async (bookId: string) => {
      if (!workspace) return;
      try {
        setNotice(t("Building Mastery Path…"));
        await generateMasteryPathFromReading(
          workspace.workspace_id,
          bookId.trim(),
        );
        setNotice(t("Mastery Path created. Open Learning Space to begin."));
      } catch (caught) {
        setNotice(
          calmActionError(caught, "create"),
        );
        throw caught;
      }
    },
    [t, workspace],
  );

  const renameWorkspace = useCallback(
    async (title: string) => {
      if (!workspace) return;
      if (!title?.trim() || title.trim() === workspace.title) return;
      setWorkspace(
        await updateReadingWorkspace(workspace.workspace_id, {
          title: title.trim(),
        }),
      );
    },
    [setWorkspace, workspace],
  );

  return {
    workspace,
    setWorkspace,
    conversations,
    setConversations,
    loading,
    submissionBlocked,
    sessionError,
    retrySession,
    error,
    notice,
    setNotice,
    material,
    annotations,
    activeTab,
    activeConversation,
    linkedSessionIds,
    activeLocator,
    setActiveLocator,
    bookmarks,
    toggleBookmark,
    removeBookmark,
    transcript,
    organizedNotes,
    setOrganizedNotes,
    refresh,
    switchMaterial,
    removeMaterial,
    newConversation,
    organizeNotes,
    buildMasteryPath,
    renameWorkspace,
    reportViewport,
  };
}
