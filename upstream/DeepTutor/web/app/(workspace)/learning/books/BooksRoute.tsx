'use client'

import { Suspense, useCallback, useEffect, useMemo, useReducer, useRef, useState } from 'react'
import dynamic from 'next/dynamic'
import { useParams, useRouter } from 'next/navigation'
import { ArrowLeft, Loader2, MessageSquare } from 'lucide-react'
import { notify } from '@/lib/notifications'
import { randomUuid } from '@/lib/random-uuid'
import { learningLibrary } from '@/lib/learning-library'
import { activeWorkspaceId } from '@/lib/workspace-scope'
import { useLearningCreation, requestedLearningCreation } from '@/components/learning/LibraryWorkspace'
import { bookRoute } from "@/lib/learning-routes";
import { useTranslation } from 'react-i18next'

import { BookApiError, bookApi, type BookWsEvent, type CreateBookPayload } from '@/lib/book-api'
import {
  adoptBookOrders,
  dropBookOrder,
  orderBook,
  retryBookOrder,
  type BookOrder,
  type MadeBook,
} from '@/lib/book-orders'
import { bookHealthKey, isWritten } from '@/lib/book-activity'
import { bookErrorMessage, bookStopReason } from '@/lib/book-errors'
import { learnerActionNotice, type LearnerActionKind } from '@/lib/learner-failure'
import { learningCaptureNote } from '@/lib/learning-capture-note'
import type {
  Block,
  BlockType,
  Book,
  BookDetail,
  BookProposal,
  GenerationTiming,
  Page,
  Spine,
  LearningCapture,
} from '@/lib/book-types'
import { RESET_BOOK_PROGRESS, emptyBookProgress, reduceBookEvent } from '@/lib/book-progress'
import { bookEventKind, bookEventPageId, useBookStream } from '@/lib/use-book-stream'
import { useBookOrders } from '@/hooks/useBookOrders'
import { keepFormDraft } from '@/hooks/useFormDraft'

import BookChatPanel from './components/BookChatPanel'
import { BookModelControl } from './components/BookModelControl'
import BookCreator from './components/BookCreator'
import BookHealthBanner from './components/BookHealthBanner'
import BookLibrary from './components/BookLibrary'
import BookPausedBanner from './components/BookPausedBanner'
import BookGenerationActivity from './components/BookGenerationActivity'
import BookSidebar from './components/BookSidebar'
import PageReader from './components/PageReader'
import LearningCapturePanel, { reviewableStatuses } from './components/LearningCapturePanel'
import SpineEditor from './components/SpineEditor'
import type { QuizAttemptArgs } from './components/blocks/QuizBlock'

const SaveToNotebookModal = dynamic(
  () => import('@/components/notebook/SaveToNotebookModal'),
  { ssr: false }
)

/**
 * Which surface is on screen.
 *
 * `opening` is the one the route can assert before any data exists: a deep
 * book URL is not the library, and defaulting to `list` while the fetch was
 * in flight drew the (still empty) library first and jumped to the book when
 * it landed — a direct link or a refresh looked like a bad route (#1440).
 */
type View = 'list' | 'opening' | 'creator' | 'spine' | 'reader'

// Blocks land one at a time during compilation. Coalescing a burst into a
// single fetch keeps a page that is actively generating from issuing one
// request per block, while still feeling immediate to a reader watching it.
const PAGE_REFRESH_DEBOUNCE_MS = 250

// Book-level events arrive in bursts too — several stages finishing together,
// or the whole recent history replayed when a subscriber (re)connects. One
// burst should cost one refresh, not one per event.
const BOOK_REFRESH_DEBOUNCE_MS = 300

/** A page fetched as a summary has its blocks stripped; hydrate before reading. */
function needsHydration(page: Page | null): boolean {
  return !!page && (!!page.outdated || (page.blocks.length === 0 && (page.block_count ?? 0) > 0))
}

/**
 * A refreshed book with the pages that were already loaded.
 *
 * The summary has no blocks. Taking it as it is emptied the chapter on screen
 * for a moment, and the reader was back at its top whenever a book was
 * finished or the connection came back.
 */
function withLoadedPages(next: BookDetail, current: BookDetail | null): BookDetail {
  if (current?.book.id !== next.book.id) return next
  const loaded = new Map(current.pages.map(page => [page.id, page]))
  return {
    ...next,
    pages: next.pages.map(page => {
      const before = loaded.get(page.id)
      if (!before?.blocks.length || !needsHydration(page)) return page
      const outdated = before.outdated || before.updated_at !== page.updated_at
      return { ...page, blocks: before.blocks, outdated }
    }),
  }
}

/** Events that only change one chapter — refetch that page alone. */
const PAGE_SCOPED_EVENTS = new Set([
  'page_planned',
  'page_compile_started',
  'block_ready',
  'block_error',
  'page_compiled',
])

/** Events that change the book itself — chapter list, status, or both. */
const BOOK_SCOPED_EVENTS = new Set([
  'spine_ready',
  'overview_ready',
  'book_ready',
  'compilation_paused',
])

export default function BookPage() {
  // Keep one loading boundary for the library and its resource routes.
  return (
    <Suspense
      fallback={
        <div className="flex h-full w-full items-center justify-center text-[var(--muted-foreground)]">
          <Loader2 className="mr-2 h-4 w-4 animate-spin" /> <BookLoadingText />
        </div>
      }
    >
      <BookPageInner />
    </Suspense>
  )
}

function BookLoadingText() {
  const { t } = useTranslation()
  return <>{t('Loading…')}</>
}

function BookPageInner() {
  const { t, i18n } = useTranslation()
  const router = useRouter()
  const routeParams = useParams<{ bookId?: string; pageId?: string }>()
  const requestedBookId = routeParams.bookId?.trim() || null
  const requestedPageId = routeParams.pageId?.trim() || null
  const [books, setBooks] = useState<Book[]>([])
  const [canCreateBook, setCanCreateBook] = useState(true)
  const [loadingBooks, setLoadingBooks] = useState(true)
  const [booksError, setBooksError] = useState<string | null>(null)
  const [view, setView] = useState<View>(requestedBookId ? 'opening' : requestedLearningCreation() ? 'creator' : 'list')

  const [selectedBookId, setSelectedBookId] = useState<string | null>(null)
  const selectionRequestRef = useRef(0)
  const [detail, setDetail] = useState<BookDetail | null>(null)
  const [selectedPageId, setSelectedPageId] = useState<string | null>(null)

  // Creator-stage state
  const orders = useBookOrders()
  /** The order that the open form is waiting for. */
  const [formOrderId, setFormOrderId] = useState<string | null>(null)
  const [confirmingProposal, setConfirmingProposal] = useState(false)
  const [pendingProposal, setPendingProposal] = useState<BookProposal | null>(null)
  const [pendingBook, setPendingBook] = useState<Book | null>(null)

  // Spine-stage state
  const [confirmingSpine, setConfirmingSpine] = useState(false)

  // Page compile state
  const [compilingPageId, setCompilingPageId] = useState<string | null>(null)

  // Phase 3 state
  const [pendingDeepDiveTopic, setPendingDeepDiveTopic] = useState<string | null>(null)
  const [chatOpen, setChatOpen] = useState(false)
  const [rebuildingBook, setRebuildingBook] = useState(false)
  const [resumingBook, setResumingBook] = useState(false)
  const [pausingBook, setPausingBook] = useState(false)
  const [supplementingBlockId, setSupplementingBlockId] = useState<string | null>(null)
  const [learningCaptures, setLearningCaptures] = useState<LearningCapture[]>([])
  const [loadingLearningCaptures, setLoadingLearningCaptures] = useState(false)
  const [captureToSave, setCaptureToSave] = useState<LearningCapture | null>(null)

  // Phase 5 — live BookEngine progress timeline state.
  const [progress, dispatchProgress] = useReducer(reduceBookEvent, null, emptyBookProgress)

  /**
   * The revision the server last confirmed, in a ref.
   *
   * The render's copy of `detail` is a snapshot, and two of these mutations
   * fire back to back inside one event handler: `handleConfirmSpine` claims a
   * revision and then immediately asks the engine to compile chapter one. No
   * state update can land between two statements, so that compile went out
   * quoting the revision from *before* the confirm and came back 409 —
   * "The book was updated by another collaborator", on a personal book, on
   * every single book, as the first thing generation ever said.
   */
  const revisionRef = useRef<number | undefined>(undefined)
  const pendingQuizSubmissions = useRef(new Map<string, { answer: string; id: string }>())

  // ── Data loaders ───────────────────────────────────────────────────

  /**
   * Run a mutation; when only our revision is behind, catch up and run it again.
   *
   * Writing a chapter takes minutes and moves the revision at its very start,
   * so in a personal book the "conflict" was the reader's own chapter: every
   * note, edit or retry made meanwhile was refused once. A shared book still
   * asks its reader to look at what somebody else changed first.
   */
  const withLatestRevision = useCallback(
    async <T,>(run: () => Promise<T>): Promise<T> => {
      try {
        return await run()
      } catch (err) {
        if (!(err instanceof BookApiError) || err.status !== 409 || !selectedBookId) throw err
        let latest: BookDetail
        try {
          latest = await bookApi.get(selectedBookId, { includeBlocks: false })
        } catch {
          // The conflict is still the error the reader can act on.
          throw err
        }
        revisionRef.current = latest.book.revision
        if (err.code !== 'book_revision_conflict' || latest.book.source === 'shared') throw err
        return await run()
      }
    },
    [selectedBookId]
  )

  /** Run a mutation, surfacing failures instead of dropping them. */
  const guard = useCallback(
    async (action: string, run: () => Promise<void>, kind?: LearnerActionKind): Promise<void> => {
      try {
        await withLatestRevision(run)
      } catch (err) {
        if (err instanceof BookApiError && err.status === 409 && selectedBookId) {
          void bookApi.get(selectedBookId, { includeBlocks: false }).then(
            latest => {
              revisionRef.current = latest.book.revision
              setDetail(current => withLoadedPages(latest, current))
            },
            () => {
              // Keep the original conflict as the actionable error.
            }
          )
        }
        notify(bookErrorMessage(err, t, i18n?.language, kind), {
          tone: 'info',
          durationMs: 8000,
        })
        console.error(`${action} failed:`, err)
      }
    },
    [withLatestRevision, selectedBookId, t, i18n?.language]
  )

  const refreshBooks = useCallback(async () => {
    setLoadingBooks(true)
    try {
      const data = await learningLibrary<Book>('books')
      setBooks(data.items)
      setCanCreateBook(data.can_create)
      setBooksError(data.unavailable_workspaces.length ? t('Some workspaces could not be loaded. Available content is shown.') : null)
    } catch {
      setBooksError(learnerActionNotice('load', i18n?.language))
    } finally {
      setLoadingBooks(false)
    }
  }, [t])

  /**
   * Load a book without its block payloads.
   *
   * Only the page being read needs its blocks; fetching every page's rendered
   * content to draw a sidebar meant a multi-chapter book cost hundreds of
   * kilobytes per refresh. `hydratePage` fills in the one page that matters.
   */
  const loadBookDetail = useCallback(async (id: string, shouldApply: () => boolean = () => true) => {
    const data = await bookApi.get(id, { includeBlocks: false })
    if (shouldApply()) {
      revisionRef.current = data.book.revision
      setDetail(current => withLoadedPages(data, current))
    }
    return data
  }, [])

  /** Replace one page in-place, leaving the rest of the book untouched. */
  const mergePage = useCallback((page: Page, generation?: GenerationTiming | null) => {
    setDetail(current => {
      if (!current || current.book.id !== page.book_id) return current
      const index = current.pages.findIndex(p => p.id === page.id)
      if (index < 0) return current
      // A slow answer can arrive after the one that says the chapter is done. Equal times
      // are right: a summary gets its blocks, or a chapter being written gets another one.
      if (page.updated_at < current.pages[index].updated_at) return current
      const pages = [...current.pages]
      pages[index] = page
      return {
        ...current,
        pages,
        generation: generation && current.generation
          ? { ...current.generation, ...generation }
          : current.generation,
      }
    })
  }, [])

  const applyBookRevision = useCallback((revision: number) => {
    // A chapter that took minutes answers with the revision it started from.
    // Later actions have moved on since; going back would refuse the next one.
    const latest = Math.max(revision, revisionRef.current ?? 0)
    revisionRef.current = latest
    setDetail(current =>
      current ? { ...current, book: { ...current.book, revision: latest } } : current
    )
  }, [])

  const hydratePage = useCallback(
    async (pageId: string) => {
      if (!selectedBookId) return
      try {
        const { page, generation } = await bookApi.getPage(selectedBookId, pageId)
        mergePage(page, generation)
      } catch (err) {
        console.error('hydratePage failed:', err)
      }
    },
    [selectedBookId, mergePage]
  )

  const refreshLearningCaptures = useCallback(
    async (bookId: string) => {
      setLoadingLearningCaptures(true)
      try {
        const { captures } = await bookApi.listLearningCaptures(bookId)
        setLearningCaptures(captures)
      } catch (err) {
        // Captures are a side panel: an empty list is calm enough, and the
        // next open loads them again. No toast while the learner reads.
        console.warn('listLearningCaptures failed:', err)
        setLearningCaptures([])
      } finally {
        setLoadingLearningCaptures(false)
      }
    },
    [t]
  )

  // Debounced per page, so a burst of block events costs one fetch.
  const pageRefreshTimers = useRef(new Map<string, ReturnType<typeof setTimeout>>())
  const schedulePageRefresh = useCallback(
    (pageId: string) => {
      const timers = pageRefreshTimers.current
      const pending = timers.get(pageId)
      if (pending) clearTimeout(pending)
      timers.set(
        pageId,
        setTimeout(() => {
          timers.delete(pageId)
          void hydratePage(pageId)
        }, PAGE_REFRESH_DEBOUNCE_MS)
      )
    },
    [hydratePage]
  )

  const bookRefreshTimer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined)
  const scheduleBookRefresh = useCallback(() => {
    if (bookRefreshTimer.current) clearTimeout(bookRefreshTimer.current)
    bookRefreshTimer.current = setTimeout(() => {
      bookRefreshTimer.current = undefined
      if (selectedBookId) void loadBookDetail(selectedBookId)
      void refreshBooks()
    }, BOOK_REFRESH_DEBOUNCE_MS)
  }, [selectedBookId, loadBookDetail, refreshBooks])

  useEffect(() => {
    const timers = pageRefreshTimers.current
    return () => {
      timers.forEach(timer => clearTimeout(timer))
      timers.clear()
      if (bookRefreshTimer.current) clearTimeout(bookRefreshTimer.current)
    }
  }, [])

  // A book that was ordered earlier arrives while the library is open.
  const waitingBooks = orders.length
  useEffect(() => {
    void refreshBooks()
  }, [refreshBooks, waitingBooks])

  // The generation timeline describes one book's run. Clear it when the reader
  // moves to another book, or the previous book's stages stay on screen.
  useEffect(() => {
    dispatchProgress(RESET_BOOK_PROGRESS)
  }, [selectedBookId])

  // ── Live event handling ────────────────────────────────────────────

  const handleBookEvent = useCallback(
    (event: BookWsEvent) => {
      dispatchProgress(event)

      const kind = bookEventKind(event)
      const pageId = bookEventPageId(event)

      // Page-scoped: refetch just that chapter. Refetching the whole book on
      // every block was the single most expensive thing this screen did.
      if (pageId && PAGE_SCOPED_EVENTS.has(kind)) {
        schedulePageRefresh(pageId)
        return
      }

      // Book-scoped: the chapter list or the book's own state moved.
      if (BOOK_SCOPED_EVENTS.has(kind)) {
        scheduleBookRefresh()
      }

      // Deliberately no toast here: `compilation_paused` is replayed to every
      // new subscriber, so a book that was paused once and resumed would pop a
      // stale alert on each reconnect. Pausing is durable state, and
      // BookPausedBanner renders it from `book.status`, which the refresh
      // above has just brought up to date.
    },
    [scheduleBookRefresh, schedulePageRefresh]
  )

  // One connection per open book, independent of any action in flight —
  // background compilation keeps streaming long after the call that queued it.
  useBookStream(selectedBookId, handleBookEvent)

  // Ideation runs before the book exists, so it has no stream of its own to
  // subscribe to; those events arrive on the creating socket instead.
  const handleCreationEvent = useCallback((event: BookWsEvent) => {
    dispatchProgress(event)
  }, [])

  // ── Selectors ──────────────────────────────────────────────────────

  const selectedPage: Page | null = useMemo(() => {
    if (!detail || !selectedPageId) return null
    return detail.pages.find(p => p.id === selectedPageId) || null
  }, [detail, selectedPageId])

  // Reading order is the page order — the sidebar shows the same sequence.
  const pageNeighbours = useMemo(() => {
    if (!detail || !selectedPageId) return { previous: null, next: null }
    const index = detail.pages.findIndex(p => p.id === selectedPageId)
    if (index < 0) return { previous: null, next: null }
    return {
      previous: detail.pages[index - 1] || null,
      next: detail.pages[index + 1] || null,
    }
  }, [detail, selectedPageId])

  const selectedPageChatSessionId = useMemo(() => {
    if (!detail?.book || !selectedPage) return null
    const sessions = detail.book.metadata?.page_chat_sessions
    return sessions?.[selectedPage.id] || null
  }, [detail?.book, selectedPage])

  const canEditBook = detail?.book.can_edit !== false
  const expectedRevision = detail?.book.revision
  /** The freshest revision we know of — see `revisionRef`. */
  const currentRevision = useCallback(
    () => revisionRef.current ?? detail?.book.revision,
    [detail]
  )

  // ── Handlers ───────────────────────────────────────────────────────

  const handleNewBook = () => {
    if (!canCreateBook) return
    setSelectedBookId(null)
    setDetail(null)
    setPendingBook(null)
    setPendingProposal(null)
    setSelectedPageId(null)
    setView('creator')
  }

  const creation = useLearningCreation(handleNewBook)

  // Defined after handleSelectBook below.
  const lastDeepLinkedBookId = useRef<string | null>(null)

  const handleSelectBook = useCallback(
    async (id: string | null, openPageId?: string | null) => {
      const requestId = ++selectionRequestRef.current
      if (!id) {
        setSelectedBookId(null)
        setDetail(null)
        setView('list')
        if (requestedBookId) router.push(bookRoute())
        return
      }
      const targetPath = bookRoute(id, openPageId)
      if (requestedBookId !== id || (openPageId && requestedPageId !== openPageId)) {
        router.push(targetPath)
      }
      setSelectedBookId(id)
      const data = await loadBookDetail(id, () => selectionRequestRef.current === requestId)
      if (selectionRequestRef.current !== requestId) return
      const hasReadableContent = data.pages.some(
        p => p.status !== 'pending' || (p.block_count ?? p.blocks.length) > 0
      )
      const canEdit = data.book.can_edit !== false
      if (canEdit && data.book.status === 'draft' && data.book.proposal) {
        setPendingBook(data.book)
        setPendingProposal(data.book.proposal)
        setView('creator')
      } else if (
        canEdit &&
        data.book.status === 'spine_ready' &&
        data.spine &&
        !hasReadableContent
      ) {
        // Spine confirmed but nothing built yet — the editor is still the right
        // place. Once any chapter exists, the reader is.
        setView('spine')
      } else {
        // Resume where the reader left off — that's what `current_page_id` is
        // for, and until now nothing ever read it.
        const requested = (openPageId && data.pages.find(p => p.id === openPageId)) || null
        const resumed = data.pages.find(p => p.id === data.progress.current_page_id) || null
        const firstReady = data.pages.find(p => p.status === 'ready') || null
        const target = requested || resumed || firstReady || data.pages[0] || null
        setSelectedPageId(target?.id || null)
        setView('reader')
      }
    },
    [loadBookDetail, requestedBookId, requestedPageId, router]
  )

  // Resource identity belongs in the path: /books/<book>[/pages/<page>].
  useEffect(() => {
    if (!requestedBookId) {
      lastDeepLinkedBookId.current = null
      if (selectedBookId) void handleSelectBook(null)
      return
    }
    if (requestedBookId === selectedBookId) return
    if (requestedBookId === lastDeepLinkedBookId.current) return
    lastDeepLinkedBookId.current = requestedBookId
    // The shell is now drawn before the book exists, so a load that fails has
    // to say so and hand the reader back; otherwise the shell is where they
    // stay. Selecting nothing returns to the library and to its URL.
    void handleSelectBook(requestedBookId, requestedPageId).catch(err => {
      if (lastDeepLinkedBookId.current !== requestedBookId) return
      notify(bookErrorMessage(err, t, i18n?.language, 'open'), {
        tone: 'info',
        durationMs: 8000,
      })
      console.error('Open book failed:', err)
      void handleSelectBook(null)
    })
  }, [requestedBookId, requestedPageId, selectedBookId, handleSelectBook, t])

  useEffect(() => {
    if (view !== 'reader' || !selectedBookId) {
      if (!selectedBookId) setLearningCaptures([])
      return
    }
    void refreshLearningCaptures(selectedBookId)
  }, [view, selectedBookId, refreshLearningCaptures])

  const handleDeleteBook = async (id: string, workspaceId = activeWorkspaceId()) => {
      // The shared menu owns the single confirmation and must receive failures.
      await bookApi.delete(id, workspaceId)
      if (selectedBookId === id) {
        setSelectedBookId(null)
        setDetail(null)
        setView('list')
        router.replace(bookRoute())
      }
      await refreshBooks()
    }

  const handleResumeBook = async () => {
    if (!detail || !canEditBook) return
    setResumingBook(true)
    try {
      await bookApi.resume(detail.book.id, currentRevision())
      await loadBookDetail(detail.book.id)
      await refreshBooks()
    } catch (err) {
      notify(bookErrorMessage(err, t, i18n?.language, 'generate'), {
        tone: 'info',
        durationMs: 8000,
      })
    } finally {
      setResumingBook(false)
    }
  }

  const handlePauseBook = async () => {
    if (!detail || !canEditBook || detail.book.status !== 'compiling') return
    setPausingBook(true)
    try {
      const result = await bookApi.pause(detail.book.id, currentRevision())
      applyBookRevision(result.book_revision)
      await loadBookDetail(detail.book.id)
      await refreshBooks()
    } catch (err) {
      notify(bookErrorMessage(err, t, i18n?.language, 'action'), {
        tone: 'info',
        durationMs: 8000,
      })
    } finally {
      setPausingBook(false)
    }
  }

  const handleRebuildBook = async () =>
    guard('Rebuild book', async () => {
      if (!detail || !canEditBook) return
      setRebuildingBook(true)
      try {
        await bookApi.rebuild(detail.book.id, true, currentRevision())
        const refreshed = await loadBookDetail(detail.book.id)
        setSelectedPageId(refreshed.pages[0]?.id || null)
        setView('reader')
        await refreshBooks()
      } finally {
        setRebuildingBook(false)
      }
    })

  // Says that the learner has left the form, for this page or for another view
  // of it. What they asked for goes on, but must not take them away from there.
  const formVisit = useRef(0)

  const tellAway = useCallback(
    (made: Promise<MadeBook | null>, workspaceId: string) =>
      made.then(
        result => {
          if (result) {
            notify(t('The proposal for “{{title}}” is ready', { title: result.book.title }), {
              tone: 'success',
              link: { label: t('Open'), href: bookRoute(result.book.id, null, workspaceId) },
            })
          }
        },
        error =>
          notify(bookErrorMessage(error, t, i18n?.language, 'create'), {
            tone: 'error',
            link: { label: t('Books'), href: bookRoute(null, null, workspaceId) },
          })
      ),
    [t, i18n?.language]
  )

  useEffect(() => {
    void adoptBookOrders().then(adopted =>
      adopted.forEach(({ made, workspaceId }) => void tellAway(made, workspaceId))
    )
  }, [tellAway])

  const handleCreate = async (payload: CreateBookPayload): Promise<'made' | 'stopped' | 'left'> => {
    const visit = formVisit.current
    const isHere = () => visit === formVisit.current
    const workspaceId = activeWorkspaceId()
    const { id, made } = orderBook(payload, workspaceId, event => {
      if (isHere()) handleCreationEvent(event)
    })
    setFormOrderId(id)
    const settled = await made.then(
      result => ({ result }),
      error => ({ error })
    )
    if (!isHere()) {
      void tellAway(made, workspaceId)
      return 'left'
    }
    setFormOrderId(null)
    if ('error' in settled) {
      // The form says what went wrong; there is nothing left to do in the list.
      dropBookOrder(id)
      throw settled.error
    }
    if (!settled.result) return 'stopped'
    const { book, proposal } = settled.result
    revisionRef.current = book.revision
    setPendingBook(book)
    setPendingProposal(proposal)
    setSelectedBookId(book.id)
    router.push(bookRoute(book.id))
    await refreshBooks()
    return 'made'
  }

  const handleDropOrder = (order: BookOrder) => {
    keepFormDraft('new-book', order.payload.user_intent)
    dropBookOrder(order.id)
  }

  const handleConfirmProposal = async (edited: BookProposal) => {
    if (!pendingBook || pendingBook.can_edit === false) return
    setConfirmingProposal(true)
    await guard('Confirm proposal', async () => {
      // No per-action event callback: the book now has a stream of its own,
      // and `useBookStream` is already listening. Passing one too would feed
      // the timeline every event twice.
      const result = await bookApi.confirmProposal(pendingBook.id, edited, currentRevision())
      setPendingBook(result.book)
      setPendingProposal(null)
      await loadBookDetail(result.book.id)
      setView('spine')
      await refreshBooks()
    }, 'generate')
    setConfirmingProposal(false)
  }

  const handleConfirmSpine = async (
    spine: Spine,
    autoCompile: boolean,
    blockTypes: string[] | null
  ) => {
    if (!detail || !canEditBook) return
    setConfirmingSpine(true)
    await guard('Confirm outline', async () => {
      const confirmed = await bookApi.confirmSpine(
        detail.book.id,
        spine,
        autoCompile,
        currentRevision(),
        blockTypes ?? undefined
      )
      // Claim the token this call just advanced before anything else runs.
      // The refresh below would also pick it up, but the compile that starts
      // in the same handler must not be able to read the old one.
      applyBookRevision(confirmed.book_revision)
      const refreshed = await loadBookDetail(detail.book.id)
      const firstPage = refreshed.pages[0] || null
      setSelectedPageId(firstPage?.id || null)
      setView('reader')
      if (firstPage && canEditBook) {
        void compilePage(firstPage.id)
      }
      await refreshBooks()
    }, 'generate')
    setConfirmingSpine(false)
  }

  const compilePage = useCallback(
    async (pageId: string, force = false) => {
      if (!selectedBookId || !canEditBook) return
      setCompilingPageId(pageId)
      try {
        // Progress arrives on the book's stream; this call just awaits the
        // finished page. The engine coalesces it with any run already in
        // flight, so opening a page the worker reached first is free.
        const run = async () => {
          const { page, book_revision } = await bookApi.compilePage(
            selectedBookId,
            pageId,
            force,
            currentRevision()
          )
          applyBookRevision(book_revision)
          mergePage(page)
          schedulePageRefresh(pageId)
        }
        try {
          await run()
        } catch (err) {
          // A stale token is not a failed compile, and telling the reader
          // "generation failed" for one is how the whole feature came to look
          // broken. Catch up on the book and ask again, once.
          if (!(err instanceof BookApiError) || err.status !== 409) throw err
          await loadBookDetail(selectedBookId)
          await run()
        }
      } catch (err) {
        notify(bookErrorMessage(err, t, i18n?.language, 'generate'), {
          tone: 'info',
          durationMs: 8000,
        })
        console.error('compilePage failed:', err)
        void loadBookDetail(selectedBookId)
      } finally {
        setCompilingPageId(current => (current === pageId ? null : current))
      }
    },
    [
      selectedBookId, canEditBook, currentRevision, applyBookRevision, mergePage,
      schedulePageRefresh, loadBookDetail, t,
    ]
  )

  const handleSelectPage = useCallback(
    (pageId: string) => {
      setSelectedPageId(pageId)
      if (selectedBookId && requestedPageId !== pageId) {
        router.push(bookRoute(selectedBookId, pageId))
      }
      if (!detail) return

      const page = detail.pages.find(p => p.id === pageId)
      if (!page) return
      // Hydration is handled by the reader effect below, which fires for
      // every route into a page — including the one that opens the book.
      if (
        canEditBook &&
        detail.book.status !== 'paused' &&
        !isWritten(page) &&
        page.status !== 'generating'
      ) {
        void compilePage(pageId)
      }
    },
    [detail, canEditBook, compilePage, requestedPageId, router, selectedBookId]
  )

  // A ?page= change on a book that is already open just moves the reader.
  const lastDeepLinkedPageId = useRef<string | null>(null)
  useEffect(() => {
    if (!requestedPageId || !requestedBookId) return
    if (requestedBookId !== selectedBookId) return
    const routeKey = `${requestedBookId}:${requestedPageId}`
    if (routeKey === lastDeepLinkedPageId.current) return
    lastDeepLinkedPageId.current = routeKey
    if (requestedPageId !== selectedPageId) handleSelectPage(requestedPageId)
  }, [requestedPageId, requestedBookId, selectedBookId, selectedPageId, handleSelectPage])

  // Opening a book lands on a page without going through `handleSelectPage`,
  // so hydrate and record the visit here too. The ref keeps recording a visit
  // from re-triggering itself when the updated progress comes back.
  const recordedVisitRef = useRef<string | null>(null)
  useEffect(() => {
    if (view !== 'reader' || !selectedBookId || !selectedPage) return
    if (needsHydration(selectedPage)) void hydratePage(selectedPage.id)

    const key = `${selectedBookId}:${selectedPage.id}`
    if (recordedVisitRef.current === key) return
    recordedVisitRef.current = key
    const bookId = selectedBookId
    void bookApi
      .markVisited(bookId, selectedPage.id)
      .then(({ progress }) =>
        setDetail(current =>
          current && current.book.id === bookId ? { ...current, progress } : current
        )
      )
      .catch(() => {
        // Position tracking is best-effort.
      })
  }, [view, selectedBookId, selectedPage, hydratePage])

  const handleUpdateBody = async (block: Block, body: string) => {
    if (!detail || !selectedPage) return
    const pageId = selectedPage.id
    try {
      const { book_revision } = await withLatestRevision(() =>
        bookApi.updateBlock({
          book_id: detail.book.id,
          page_id: pageId,
          block_id: block.id,
          body,
          expected_revision: currentRevision(),
        })
      )
      applyBookRevision(book_revision)
      await hydratePage(pageId)
    } catch (err) {
      console.warn('saveBlockEdit failed:', err)
      notify(bookErrorMessage(err, t, i18n?.language, 'save'), {
        tone: 'info',
        durationMs: 8000,
      })
      if (err instanceof BookApiError && err.status === 409) {
        await loadBookDetail(detail.book.id)
      }
      throw err
    }
  }

  const handleToggleBookmark = async () =>
    guard('Bookmark', async () => {
      if (!detail || !selectedPage) return
      const bookId = detail.book.id
      const { progress } = await bookApi.toggleBookmark(bookId, selectedPage.id)
      setDetail(current =>
        current && current.book.id === bookId ? { ...current, progress } : current
      )
    })

  const handleRegenerateBlock = async (block: Block) => {
    if (!detail || !selectedPage) return
    const pageId = selectedPage.id
    try {
      const { book_revision } = await withLatestRevision(() =>
        bookApi.regenerateBlock(detail.book.id, pageId, block.id, undefined, currentRevision())
      )
      applyBookRevision(book_revision)
    } catch (err) {
      notify(bookErrorMessage(err, t, i18n?.language, 'generate'), {
        tone: 'info',
        durationMs: 8000,
      })
      console.error('regenerateBlock failed:', err)
    } finally {
      await hydratePage(pageId)
    }
  }

  const handleDeleteBlock = async (block: Block) =>
    guard('Delete block', async () => {
      if (!detail || !selectedPage) return
      const { book_revision } = await bookApi.deleteBlock(
        detail.book.id,
        selectedPage.id,
        block.id,
        currentRevision()
      )
      applyBookRevision(book_revision)
      await hydratePage(selectedPage.id)
    })

  const handleMoveBlock = async (block: Block, direction: 'up' | 'down') =>
    guard('Move block', async () => {
      if (!detail || !selectedPage) return
      const idx = selectedPage.blocks.findIndex(b => b.id === block.id)
      if (idx < 0) return
      const newPos = direction === 'up' ? idx - 1 : idx + 1
      if (newPos < 0 || newPos >= selectedPage.blocks.length) return
      const { book_revision } = await bookApi.moveBlock(
        detail.book.id,
        selectedPage.id,
        block.id,
        newPos,
        currentRevision()
      )
      applyBookRevision(book_revision)
      await hydratePage(selectedPage.id)
    })

  const handleChangeBlockType = async (block: Block, newType: BlockType) =>
    guard('Change block type', async () => {
      if (!detail || !selectedPage) return
      const { book_revision } = await bookApi.changeBlockType({
        book_id: detail.book.id,
        page_id: selectedPage.id,
        block_id: block.id,
        new_type: newType,
        expected_revision: currentRevision(),
      })
      applyBookRevision(book_revision)
      await hydratePage(selectedPage.id)
    })

  const handleInsertBlock = async (block_type: BlockType) =>
    guard('Insert block', async () => {
      if (!detail || !selectedPage) return
      const { book_revision } = await bookApi.insertBlock({
        book_id: detail.book.id,
        page_id: selectedPage.id,
        block_type,
        expected_revision: currentRevision(),
      })
      applyBookRevision(book_revision)
      await hydratePage(selectedPage.id)
    })

  const handleDeepDive = async (topic: string, blockId: string) =>
    guard('Deep dive', async () => {
      if (!detail || !selectedPage) return
      setPendingDeepDiveTopic(topic)
      try {
        const result = await bookApi.deepDive({
          book_id: detail.book.id,
          parent_page_id: selectedPage.id,
          topic,
          block_id: blockId,
          expected_revision: currentRevision(),
        })
        applyBookRevision(result.book_revision)
        // A deep dive adds a page, so the chapter list itself changed.
        const refreshed = await loadBookDetail(detail.book.id)
        const newPage = refreshed.pages.find(p => p.id === result.page.id)
        if (newPage) {
          setSelectedPageId(newPage.id)
          mergePage(result.page)
        }
      } finally {
        setPendingDeepDiveTopic(null)
      }
    })

  const handleQuizAttempt = async (block: Block, args: QuizAttemptArgs) =>
    guard('Record answer', async () => {
      if (!detail || !selectedPage) return
      const bookId = detail.book.id
      const key = `${bookId}:${selectedPage.id}:${block.id}:${args.questionId || ''}`
      const answer = `${args.userAnswer || ''}:${String(args.isCorrect)}`
      const pending = pendingQuizSubmissions.current.get(key)
      const submissionId = pending?.answer === answer ? pending.id : randomUuid()
      pendingQuizSubmissions.current.set(key, { answer, id: submissionId })
      const { progress } = await bookApi.recordQuizAttempt({
        book_id: bookId,
        page_id: selectedPage.id,
        block_id: block.id,
        question_id: args.questionId,
        user_answer: args.userAnswer,
        is_correct: args.isCorrect,
        submission_id: submissionId,
      })
      if (pendingQuizSubmissions.current.get(key)?.id === submissionId) {
        pendingQuizSubmissions.current.delete(key)
        setDetail(current =>
          current && current.book.id === bookId ? { ...current, progress } : current
        )
      }
    })

  /**
   * Add a remediation callout + explanation + easier quiz for a topic.
   *
   * Explicitly requested, never automatic. This grows the page by three
   * generated blocks, and having that happen unannounced under the reader —
   * once per wrong click, with nothing stopping a second round — was both
   * startling and expensive.
   */
  const handleRequestSupplement = async (block: Block) => {
    if (!detail || !selectedPage) return
    const pageId = selectedPage.id
    const topic = (block.params?.topic as string | undefined) || selectedPage.title || ''
    setSupplementingBlockId(block.id)
    try {
      const { block: added, book_revision } = await withLatestRevision(() =>
        bookApi.supplement(detail.book.id, pageId, topic, currentRevision(), block.id)
      )
      applyBookRevision(book_revision)
      await hydratePage(pageId)
      // Also when it was there already: the reader asked to see it.
      requestAnimationFrame(() =>
        document
          .getElementById(`block-${added.id}`)
          ?.scrollIntoView({ behavior: 'smooth', block: 'start' })
      )
    } catch (err) {
      console.warn('supplementBlock failed:', err)
      notify(bookErrorMessage(err, t, i18n?.language, 'generate'), {
        tone: 'info',
        durationMs: 8000,
      })
    } finally {
      setSupplementingBlockId(null)
    }
  }

  const refreshCapturesSorted = useCallback((captures: LearningCapture[]) => {
    return [...captures].sort((a, b) => b.updated_at - a.updated_at)
  }, [])

  const applyCapturePatch = useCallback(
    (capture: LearningCapture) => {
      setLearningCaptures(current =>
        refreshCapturesSorted(
          current.some(item => item.id === capture.id)
            ? current.map(item => (item.id === capture.id ? capture : item))
            : [capture, ...current]
        )
      )
    },
    [refreshCapturesSorted]
  )

  const handleCaptureSelection = async (payload: {
    page_id: string
    block_id: string
    source_text: string
    context_before?: string
    context_after?: string
    source_locator?: string
  }) => {
    if (!detail) return
    const result = await bookApi.createLearningCapture(detail.book.id, {
      ...payload,
      book_title: detail.book.title,
      chapter_title: selectedPage?.title || '',
    })
    applyCapturePatch(result.capture)
  }

  /** The notebook has it. Only now is the highlight settled. */
  const handleCaptureSaved = async (capture: LearningCapture) => {
    if (!reviewableStatuses.has(capture.status)) return
    const result = await bookApi.updateLearningCapture(capture.book_id, capture.id, {
      status: 'approved',
    })
    applyCapturePatch(result.capture)
  }

  const captureNote = useMemo(
    () => (captureToSave ? learningCaptureNote(captureToSave, t) : null),
    [captureToSave, t]
  )

  const handleRejectCapture = async (capture: LearningCapture) => {
    if (!detail) return
    const result = await bookApi.updateLearningCapture(detail.book.id, capture.id, {
      status: 'rejected',
    })
    applyCapturePatch(result.capture)
    notify(t('Capture rejected'), {
      tone: 'info',
      durationMs: 3000,
    })
  }

  const handlePageChatSession = async (sessionId: string) =>
    guard('Link chat session', async () => {
      if (!detail || !selectedPage || !sessionId) return
      const existing = detail.book.metadata?.page_chat_sessions?.[selectedPage.id]
      if (existing === sessionId) return
      const result = await bookApi.setPageChatSession(detail.book.id, selectedPage.id, sessionId)
      setDetail(current =>
        current && current.book.id === result.book.id ? { ...current, book: result.book } : current
      )
    })

  // ── Render ─────────────────────────────────────────────────────────

  // A client-side route change may arrive before the next book's detail.
  // Keep the previous reader, sidebar, and activity out of the new URL.
  const elsewhere = requestedBookId && (selectedBookId !== requestedBookId || detail?.book.id !== requestedBookId)
  // The outline of the draft on screen may come without an answer to its own request: a computer
  // that goes to sleep cuts the page's connections, and the outline is written all the same.
  const outlined = view === 'creator' && detail?.book.id === pendingBook?.id &&
    detail?.book.status === 'spine_ready' && Boolean(detail.spine)
  const displayView = elsewhere ? 'opening' : outlined ? 'spine' : view

  useEffect(
    () => () => {
      formVisit.current += 1
      setFormOrderId(null)
    },
    [displayView]
  )

  return (
    <div className="flex h-full w-full">
      {displayView !== 'list' && displayView !== 'creator' && displayView !== 'opening' && (
        <BookSidebar
          book={detail?.book || pendingBook || null}
          onBackToLibrary={() => void handleSelectBook(null)}
          pages={detail?.pages || []}
          selectedPageId={selectedPageId}
          onSelectPage={handleSelectPage}
          onRebuild={detail && canEditBook ? () => void handleRebuildBook() : undefined}
          rebuilding={rebuildingBook}
          onDemand={Boolean(detail?.generation?.on_demand)}
          onDelete={detail && detail.book.can_delete !== false ? () => handleDeleteBook(detail.book.id, detail.book.content_workspace_id ?? activeWorkspaceId()) : undefined}
          visitedPageIds={detail?.progress.visited_page_ids}
          bookmarkedPageIds={detail?.progress.bookmarked_page_ids}
        />
      )}

      <main className="relative flex flex-1 overflow-hidden bg-[var(--background)]">
        {/* One slot, one place, every view. The predecessor put a gradient
            progress card *inside* the creator's scrolling content and a
            second chip floating over the corner, so starting generation
            shoved the page down, finishing it snapped the page back, and the
            two readouts disagreed about what to show. Fixed slot above the
            view: it changes height only when the reader asks it to. */}
        <div className="flex min-w-0 flex-1 flex-col overflow-hidden">
          {displayView !== 'list' && displayView !== 'opening' && (detail?.book || pendingBook) && (
            <BookModelControl
              key={(detail?.book || pendingBook)!.id}
              book={(detail?.book || pendingBook)!}
              disabled={confirmingProposal || confirmingSpine || rebuildingBook}
              onDemand={Boolean(detail?.generation?.on_demand)}
              onUpdated={(book) => {
                setPendingBook(current => current?.id === book.id ? book : current)
                setDetail(current => current?.book.id === book.id ? { ...current, book } : current)
                applyBookRevision(book.revision)
              }}
            />
          )}
          {displayView !== 'list' && displayView !== 'opening' && (
            <BookGenerationActivity
              book={detail?.book || pendingBook || null}
              pages={detail?.pages || []}
              spine={detail?.spine}
              generation={detail?.generation}
              progress={progress}
              onOpenPage={detail ? handleSelectPage : undefined}
              onPause={
                canEditBook && detail?.book.status === 'compiling'
                  ? () => void handlePauseBook()
                  : undefined
              }
              onResume={canEditBook && detail ? () => void handleResumeBook() : undefined}
              pausing={pausingBook}
              resuming={resumingBook}
            />
          )}
          <div className="min-h-0 flex-1 overflow-hidden">
          {displayView === 'opening' && (
            <div role="status" aria-busy="true" className="flex h-full w-full items-center justify-center gap-2 text-[12px] text-[var(--muted-foreground)]">
              <Loader2 className="h-4 w-4 animate-spin" />
              <BookLoadingText />
            </div>
          )}

          {displayView === 'list' && (
            <BookLibrary
              books={books}
              loading={loadingBooks}
              error={booksError}
              onRetry={() => void refreshBooks()}
              canCreate={canCreateBook}
              onNewBook={creation.begin}
              onSelectBook={(id, workspaceId) => {
                if (workspaceId !== activeWorkspaceId()) router.push(bookRoute(id, null, workspaceId))
                else void handleSelectBook(id)
              }}
              onDeleteBook={handleDeleteBook}
              onRetryOrder={order => void tellAway(retryBookOrder(order.id), order.workspaceId)}
              onDropOrder={handleDropOrder}
            />
          )}

          {displayView === 'creator' && (
            <div className="h-full overflow-y-auto [scrollbar-gutter:stable]">
              <BookCreator
                back={<button type="button" onClick={() => void handleSelectBook(null)} className="inline-flex items-center gap-1.5 text-xs text-muted-foreground hover:text-foreground"><ArrowLeft size={14} />{t('All books')}</button>}
                book={pendingBook}
                inputs={detail && detail.book.id === pendingBook?.id ? detail.inputs : null}
                onCreate={handleCreate}
                order={orders.find(order => order.id === formOrderId)}
                onStopWaiting={dropBookOrder}
                proposal={pendingProposal}
                onConfirmProposal={handleConfirmProposal}
                confirmLoading={confirmingProposal}
              />
            </div>
          )}

          {displayView === 'spine' && detail?.spine && (
            <div className="flex h-full flex-col overflow-hidden">
              <div className="flex-1 overflow-hidden">
                <SpineEditor
                  key={`${detail.spine.book_id}:${detail.spine.version}`}
                  spine={detail.spine}
                  onConfirm={handleConfirmSpine}
                  loading={confirmingSpine}
                  depth={detail.book.depth}
                  language={detail.book.language}
                  chapterLength={detail.book.proposal?.chapter_length}
                  initialBlockTypes={
                    Array.isArray(detail.book.metadata?.block_types)
                      ? (detail.book.metadata.block_types as string[])
                      : undefined
                  }
                />
              </div>
            </div>
          )}

          {displayView === 'reader' && (
            // Column layout so banners push the reader down instead of
            // overflowing it — `PageReader` fills whatever height is left.
            <div className="flex h-full flex-col overflow-hidden">
              <BookPausedBanner
                book={detail?.book || null}
                onResume={canEditBook ? () => void handleResumeBook() : undefined}
                resuming={resumingBook}
              />
              <BookHealthBanner
                bookId={selectedBookId}
                refreshKey={bookHealthKey(detail)}
                expectedRevision={expectedRevision}
                onRevisionChange={applyBookRevision}
                explorationFailed={!!detail?.book.metadata?.exploration_failed}
                failuresExplained={Boolean(bookStopReason(detail?.book))}
                onRecompile={
                  canEditBook
                    ? pageId => {
                        setSelectedPageId(pageId)
                        void compilePage(pageId, true)
                      }
                    : undefined
                }
              />
              {detail?.book.source === 'shared' && (
                <div className="mx-6 mt-3 rounded-lg border border-sky-300/60 bg-sky-50 px-3 py-2 text-xs text-sky-900 dark:border-sky-500/30 dark:bg-sky-500/10 dark:text-sky-100">
                  {canEditBook
                    ? t(
                        'Shared book: content edits affect everyone who can access it. Reading progress and captures remain private to you.'
                      )
                    : t(
                        'Shared book (read only): your reading progress, bookmarks and captures remain private to you.'
                      )}
                </div>
              )}
              {/* The reader owns the height that is left; the capture inbox
                  sits under it at its natural height. Both need this to be a
                  flex column — a plain block here collapses `PageReader`'s
                  `h-full` to auto, which stops the body scrolling and pushes
                  the page-turn footer out of view. */}
              <div className="flex min-h-0 flex-1 flex-col overflow-hidden">
                <div className="min-h-0 flex-1 overflow-hidden">
                  <PageReader
                    page={selectedPage}
                    bookId={detail?.book.id}
                    bookLanguage={detail?.book.language}
                    shared={detail?.book.source === 'shared'}
                    writtenFrom={
                      detail?.spine?.chapters.find(({ id }) => id === selectedPage?.chapter_id)?.places
                    }
                    loading={!!compilingPageId && compilingPageId === selectedPage?.id}
                    onRegenerateBlock={
                      canEditBook ? block => void handleRegenerateBlock(block) : undefined
                    }
                    onDeleteBlock={canEditBook ? block => void handleDeleteBlock(block) : undefined}
                    onMoveBlock={(block, dir) =>
                      canEditBook ? void handleMoveBlock(block, dir) : undefined
                    }
                    onChangeBlockType={(block, t) =>
                      canEditBook ? void handleChangeBlockType(block, t) : undefined
                    }
                    onInsertBlock={canEditBook ? t => handleInsertBlock(t) : undefined}
                    onDeepDive={(topic, blockId) =>
                      canEditBook ? handleDeepDive(topic, blockId) : undefined
                    }
                    onOpenPage={pageId => handleSelectPage(pageId)}
                    onQuizAttempt={(block, args) => void handleQuizAttempt(block, args)}
                    onRequestSupplement={
                      canEditBook ? block => void handleRequestSupplement(block) : undefined
                    }
                    supplementingBlockId={supplementingBlockId}
                    onUpdateBody={canEditBook ? handleUpdateBody : undefined}
                    attempts={detail?.progress.quiz_attempts}
                    previousPage={pageNeighbours.previous}
                    nextPage={pageNeighbours.next}
                    onNavigate={handleSelectPage}
                    bookmarked={
                      !!selectedPage &&
                      !!detail?.progress.bookmarked_page_ids.includes(selectedPage.id)
                    }
                    onToggleBookmark={() => void handleToggleBookmark()}
                    pendingDeepDiveTopic={pendingDeepDiveTopic}
                    onRecompile={
                      canEditBook && selectedPage
                        ? () => void compilePage(selectedPage.id, true)
                        : undefined
                    }
                    onWriteMissing={
                      canEditBook && selectedPage
                        ? () => void compilePage(selectedPage.id)
                        : undefined
                    }
                    onCaptureSelection={payload =>
                      void guard('Save selection', () => handleCaptureSelection(payload))
                    }
                  />
                </div>
                {/* The wrapper goes with the panel: a bordered strip with
                    nothing in it is the same occupied space by another name. */}
                {learningCaptures.length > 0 && (
                <div className="shrink-0 border-t border-[var(--border)] px-8 py-3">
                  <LearningCapturePanel
                    captures={learningCaptures}
                    loading={loadingLearningCaptures}
                    onSave={setCaptureToSave}
                    onReject={capture =>
                      void guard('Reject capture', () => handleRejectCapture(capture))
                    }
                  />
                </div>
                )}
              </div>
            </div>
          )}

          {displayView === 'spine' && !detail?.spine && (
            <div className="flex h-full items-center justify-center text-[var(--muted-foreground)]">
              <Loader2 className="mr-2 h-4 w-4 animate-spin" /> {t('Loading spine…')}
            </div>
          )}
          </div>
        </div>

        {displayView === 'reader' && !chatOpen && (
          <button
            onClick={() => setChatOpen(true)}
            className="absolute bottom-20 right-4 inline-flex items-center gap-2 rounded-full bg-[var(--primary)] px-4 py-2 text-sm font-medium text-[var(--primary-foreground)] shadow-lg hover:opacity-90"
          >
            <MessageSquare className="h-4 w-4" />
            {t('Chat')}
          </button>
        )}

        {displayView === 'reader' && chatOpen && (
          <BookChatPanel
            book={detail?.book || null}
            page={selectedPage}
            open={chatOpen}
            onClose={() => setChatOpen(false)}
            initialSessionId={selectedPageChatSessionId}
            onSessionResolved={sessionId => void handlePageChatSession(sessionId)}
          />
        )}

        {captureToSave && (
          <SaveToNotebookModal
            open
            payload={captureNote}
            onClose={() => setCaptureToSave(null)}
            onSaved={() =>
              void guard('Save selection', () => handleCaptureSaved(captureToSave))
            }
          />
        )}
      </main>
    </div>
  )
}
