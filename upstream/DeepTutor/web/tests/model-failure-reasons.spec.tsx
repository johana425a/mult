import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import BookHealthBanner from '@/app/(workspace)/learning/books/components/BookHealthBanner'
import BookPausedBanner from '@/app/(workspace)/learning/books/components/BookPausedBanner'
import PageReader from '@/app/(workspace)/learning/books/components/PageReader'
import BlockRenderer from '@/app/(workspace)/learning/books/components/blocks/BlockRenderer'
import { initI18n } from '@/i18n/init'
import { buildBookActivity } from '@/lib/book-activity'
import { BookApiError, bookApi } from '@/lib/book-api'
import { bookErrorMessage } from '@/lib/book-errors'
import { emptyBookProgress } from '@/lib/book-progress'
import type { Block, Book, Page } from '@/lib/book-types'
import { readingActionError } from '@/lib/reading-notes'

// The outline beside a chapter follows the scroll position, which a test page has not.
vi.mock('@/app/(workspace)/learning/books/components/PageOutlineNav', () => ({ default: () => null }))
vi.mock('@/components/common/MarkdownRenderer', () => ({ default: ({ content }: { content: string }) => <p>{content}</p> }))

// The sentences of integration/model_failures.py, as the server sends them.
const EMPTY_ACCOUNT = 'The selected provider reports a usage limit for this account. Check that account quota.'
const REFUSED_KEY = 'The selected model account needs authorization. Reconnect it in model settings.'
const ACCOUNT_IN_CHINESE = /额度或余额用完了.*换一个模型/

const i18n = initI18n('zh')
const t = i18n.t.bind(i18n) as (key: string) => string

afterEach(cleanup)

describe('why the model wrote nothing', () => {
  it('is said when a book cannot be made', () => {
    const said = (error: unknown) => bookErrorMessage(error, t, 'zh', 'create')
    expect(said(new BookApiError(EMPTY_ACCOUNT, 502, 'model_rate_or_quota_limit'))).toMatch(ACCOUNT_IN_CHINESE)
    // A plain request puts its path in front of the server's words.
    const request = new BookApiError(
      `book api /books/confirm-spine → 502: ${REFUSED_KEY}`, 502, 'model_authentication_required', undefined, REFUSED_KEY)
    expect(said(request)).toContain('模型设置')
    // The settings no longer hold the book's model, and trying again would not help.
    const gone = 'The model this book is written with was removed or replaced in the settings. Choose its model again at the top of the book, then go on.'
    expect(said(new BookApiError(gone, 502, 'model_selection_required'))).toMatch(/书籍生成模型.*重新选一个/)
    // A refusal has no code, but words of its own.
    expect(said(new BookApiError('A learning requirement is required', 422))).toBe('请填写学习目标。')
    // What nobody wrote for the reader stays out of sight.
    expect(said(new BookApiError('[deepseek] HTTP 402 Insufficient Balance', 500))).toBe('这次没创建成功，可以再试一次。')
  })

  it('stands on a book that stopped itself, and raw text does not', () => {
    const paused = (metadata: object) => ({ id: 'b1', status: 'paused', metadata }) as unknown as Book
    const { rerender, container } = render(
      <BookPausedBanner book={paused({ pause_kind: 'provider', pause_reason: EMPTY_ACCOUNT })} />)
    expect(screen.getByText(ACCOUNT_IN_CHINESE)).toBeInTheDocument()
    // Books stopped by an earlier version hold what the provider said.
    rerender(<BookPausedBanner book={paused({ pause_kind: 'provider', pause_reason: 'rate_limit: [openai] HTTP 429' })} />)
    expect(container).not.toHaveTextContent('HTTP')
    rerender(<BookPausedBanner book={paused({ pause_kind: 'user', pause_reason: 'Paused by user.' })} />)
    expect(container).not.toHaveTextContent('Paused by user.')
  })

  it('stands where a part of the chapter is missing', () => {
    const part = (status: string, failure: object) => ({
      id: 'k1', type: 'text', status, payload: { content: '酶降低活化能' }, source_anchors: [], metadata: { failure },
    }) as unknown as Block
    const { rerender } = render(<BlockRenderer block={part('error', { reason: EMPTY_ACCOUNT })} />)
    expect(screen.getByText(ACCOUNT_IN_CHINESE)).toBeInTheDocument()
    rerender(<BlockRenderer block={part('error', { message: 'LLM returned no visible text content.' })} />)
    expect(screen.getByText('这次没生成完，已有内容都保留着，可以再试一次。')).toBeInTheDocument()
    // The earlier version is still there, and so is the reason that it is the earlier one.
    rerender(<BlockRenderer block={part('ready', { reason: EMPTY_ACCOUNT })} />)
    expect(screen.getByText(ACCOUNT_IN_CHINESE)).toBeInTheDocument()
  })

  it('is said when an action on a page stops', () => {
    const stopped = (message: string) => readingActionError({ code: 'reading_action_model', message })?.message
    expect(stopped(EMPTY_ACCOUNT)).toMatch(ACCOUNT_IN_CHINESE)
    expect(stopped('[openai] HTTP 402')).toBe('模型没有回答。请在设置里检查模型，或稍后再试。')
  })

  it('is said once at the top of a stopped book', async () => {
    vi.spyOn(bookApi, 'health').mockResolvedValue({
      kb_drift: { has_drift: false }, log_health: { block_failures: 0 },
      generation: { failed_pages: 0, failed_blocks: 6, failure_categories: { quota: 6 } },
    } as never)
    const { rerender } = render(<BookHealthBanner bookId="b1" refreshKey={1} />)
    expect(await screen.findByText(/6 个内容块生成失败/)).toBeInTheDocument()
    rerender(<BookHealthBanner bookId="b1" refreshKey={1} failuresExplained />)
    expect(screen.queryByText(/6 个内容块生成失败/)).toBeNull()
  })
})

describe('a chapter that the model did not finish', () => {
  const page = (status: string, blocks: object[], error: string) => ({
    id: 'p1', book_id: 'b1', chapter_id: 'c1', title: '活化能', learning_objectives: [], content_type: 'theory',
    status, order: 1, blocks, error,
  }) as unknown as Page
  const part = (id: string, status: string) => ({
    id, type: 'text', status, payload: { content: '酶降低活化能' }, source_anchors: [],
    metadata: status === 'error' ? { failure: { reason: EMPTY_ACCOUNT } } : {},
  })

  it('gets the parts that it lacks, and keeps the others', () => {
    const onWriteMissing = vi.fn(), onRecompile = vi.fn()
    render(<PageReader page={page('partial', [part('k1', 'ready'), part('k2', 'error')], '1/2 blocks failed.')}
      onWriteMissing={onWriteMissing} onRecompile={onRecompile} />)
    fireEvent.click(screen.getByRole('button', { name: '补上缺的部分' }))
    expect(onWriteMissing).toHaveBeenCalledOnce()
    expect(onRecompile).not.toHaveBeenCalled()
  })

  it('is not called empty when nothing of it was written', () => {
    const onWriteMissing = vi.fn()
    const { container } = render(
      <PageReader page={page('error', [], 'Compilation failed: HTTP 402')} onWriteMissing={onWriteMissing} />)
    expect(screen.getByText('本章没有写成。')).toBeInTheDocument()
    expect(container).not.toHaveTextContent('本章还没有任何内容')
    fireEvent.click(screen.getByRole('button', { name: '生成本章' }))
    expect(onWriteMissing).toHaveBeenCalledOnce()
  })

  it('is listed in the reader\'s language', () => {
    const activity = buildBookActivity({
      book: { id: 'b1', status: 'paused', metadata: {} } as unknown as Book, spine: null, progress: emptyBookProgress(), t,
      pages: [page('partial', [part('k1', 'ready'), part('k2', 'error')], '1/2 blocks failed.'),
        { ...page('error', [], 'Compilation failed: HTTP 402'), id: 'p2', order: 2 }],
    } as never)
    expect(activity.chapters.map(({ detail }) => detail)).toEqual(['部分内容块生成失败', '本章没有写成。'])
  })
})
