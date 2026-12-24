import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import { initI18n } from '@/i18n/init'
import BookCreator from '@/app/(workspace)/learning/books/components/BookCreator'
import SpineEditor from '@/app/(workspace)/learning/books/components/SpineEditor'
import type { Book, Spine } from '@/lib/book-types'

initI18n('en')
const estimateBasis = vi.hoisted(() => vi.fn())
vi.mock('@/lib/book-api', () => ({
  bookApi: { blockTypes: () => Promise.resolve({ block_types: [] }), estimateBasis },
}))
vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn() }), usePathname: () => '/learning/books', useSearchParams: () => new URLSearchParams(),
}))
vi.mock('@/hooks/useChatWorkspaces', () => ({ useChatWorkspaces: () => ({ workspaces: [], error: '' }) }))
vi.mock('@/context/AppShellContext', () => ({ useAppShell: () => ({ language: 'en' }) }))
vi.mock('@/components/workspaces/WorkspaceSourceStatus', () => ({ WorkspaceSourceStatus: () => null }))
vi.mock('@/components/common/UnifiedModelControl', () => ({ UnifiedModelControl: () => null }))
vi.mock('@/hooks/useTopicSourceLibrary', async original => ({
  ...(await original<typeof import('@/hooks/useTopicSourceLibrary')>()),
  useTopicSourceLibrary: () => ({ library: {}, loading: false, candidates: [], childLists: {}, loadChildren: vi.fn() }),
}))
vi.mock('@/components/space/learning/TopicWizardSteps', () => ({ SourcesStep: () => null }))

const draft = { id: 'bk_1', depth: 'deep', knowledge_bases: [], language: 'ja', llm_selection: null } as unknown as Book
const proposal = { title: 'The seven-minute post office', description: '', scope: '', target_level: 'mixed', estimated_chapters: 6, rationale: '' }
const field = () => screen.getByLabelText('Words per chapter') as HTMLInputElement

beforeEach(() => {
  sessionStorage.clear()
  estimateBasis.mockReset().mockResolvedValue({ basis: { theory: { blocks: 2, words: 700, seconds: 90 } } })
})

function Proposal({ length, onConfirm }: { length?: [number, number]; onConfirm: () => void }) {
  return <BookCreator onCreate={vi.fn()} onConfirmProposal={onConfirm} book={draft}
    proposal={{ ...proposal, chapter_length: length ?? null }}
    inputs={{ user_intent: 'x', source_mode: 'general', language: 'ja', sources: [] }} />
}

it('shows the length that was asked for, and confirms the one the learner types', () => {
  const confirm = vi.fn()
  render(<Proposal length={[600, 800]} onConfirm={confirm} />)
  expect(field().value).toBe('600–800')
  // One key after the other; a length that is not finished yet stays as it is typed.
  for (const typed of ['1000', '1000-', '1000-1', '1000-1200']) {
    fireEvent.change(field(), { target: { value: typed } })
    expect(field().value).toBe(typed)
  }
  fireEvent.blur(field())
  expect(field().value).toBe('1000–1200')
  fireEvent.click(screen.getByText('Confirm proposal & build spine'))
  expect(confirm).toHaveBeenCalledWith(expect.objectContaining({ chapter_length: [1000, 1200] }))
})

it('leaves the length to the depth where nobody asked for one', () => {
  const confirm = vi.fn()
  render(<Proposal onConfirm={confirm} />)
  expect([field().value, field().placeholder]).toEqual(['', 'Set by the depth'])
  fireEvent.click(screen.getByText('Confirm proposal & build spine'))
  expect(confirm).toHaveBeenCalledWith(expect.objectContaining({ chapter_length: null }))
})

it('estimates with the language of the book and the length of its chapters', async () => {
  const spine = {
    book_id: 'b', version: 1, updated_at: 0,
    chapters: ['Keys', 'Seven minutes'].map((title, order) => ({
      id: `c${order}`, title, learning_objectives: [], content_type: 'theory', source_anchors: [], prerequisites: [], page_ids: [], summary: '', order,
    })),
  } as unknown as Spine
  render(<SpineEditor spine={spine} onConfirm={vi.fn()} depth="deep" language="ja" chapterLength={[600, 800]} />)
  await waitFor(() => expect(screen.getByText('~1400 words')).toBeInTheDocument())
  expect(estimateBasis.mock.calls).toEqual([['deep', 'ja', '600-800']])
})
