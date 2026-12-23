import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'

import SpineEditor from '@/app/(workspace)/learning/books/components/SpineEditor'
import { BlockOrigin, ChapterOrigin, WrittenFrom } from '@/app/(workspace)/learning/books/components/WrittenFrom'
import { initI18n } from '@/i18n/init'
import type { Block, Chapter, Page, SourceAnchor, SourcePlace, Spine } from '@/lib/book-types'

initI18n('en')

const place = vi.hoisted(() => vi.fn())
const push = vi.hoisted(() => vi.fn())
vi.mock('@/lib/material-places', () => ({ placeOfBookSource: place }))
vi.mock('next/navigation', () => ({ useRouter: () => ({ push }) }))
vi.mock('next/dynamic', () => ({
  default: () => ({ source }: { source: { filename: string; page: number } }) => (
    <div role="dialog">{`${source.filename} at ${source.page}`}</div>
  ),
}))
vi.mock('@/lib/book-api', () => ({
  bookApi: {
    blockTypes: () => Promise.resolve({ block_types: [] }),
    estimateBasis: () => Promise.resolve({ basis: {} }),
  },
}))

beforeEach(() => {
  vi.clearAllMocks()
  place.mockResolvedValue({ route: '/learning/reading/rw_1' })
})

function pages(first: number, last: number, name = 'Biochemistry.pdf', source_id = 's0'): SourcePlace {
  return { source_id, material: source_id, name, label: '', first: ['page', `${first}`], last: ['page', `${last}`] }
}

const block = (metadata: object, source_anchors: SourceAnchor[] = [], type = 'text') =>
  ({ id: 'b', type, metadata, source_anchors }) as unknown as Block
const at = (place: SourcePlace): SourceAnchor => ({ kind: 'workspace_file', ref: '', snippet: '', place })
const base = (kb_name: string): SourceAnchor => ({ kind: 'kb', ref: 'd1', snippet: '', kb_name })
const NOTHING = 'Your materials say nothing about this. It is general knowledge of the model.'

it('opens the first of the pages that a chapter is written from', async () => {
  render(<WrittenFrom bookId="b1" places={[pages(12, 14), pages(20, 20), pages(3, 3, 'Notes.pdf', 's1')]} />)
  // A material is named once, on its first pages.
  expect(screen.getAllByRole('button').map(chip => chip.textContent)).toEqual([
    'Biochemistry.pdfPages 12–14', 'Page 20', 'Notes.pdfPage 3',
  ])
  fireEvent.click(screen.getByRole('button', { name: 'Open Biochemistry.pdf · Page 20' }))
  await waitFor(() => expect(push).toHaveBeenCalledWith(expect.stringContaining('/learning/reading/rw_1')))
  expect(place).toHaveBeenCalledWith('b1', 's0', pages(20, 20))
  // A file opens beside the book.
  place.mockResolvedValue({ file: { filename: 'Notes.pdf', mimeType: 'application/pdf', url: '/files/n', size: 1, page: 3 } })
  fireEvent.click(screen.getByRole('button', { name: 'Open Notes.pdf · Page 3' }))
  expect(await screen.findByRole('dialog')).toHaveTextContent('Notes.pdf at 3')
})

it('has nothing to open in a shared book and in a note', () => {
  const note = { ...pages(1, 1, 'My notes', ''), first: [], last: [] }
  const { rerender } = render(<WrittenFrom bookId="b1" places={[pages(12, 14), note]} />)
  expect(screen.getAllByRole('button')).toHaveLength(1)
  expect(screen.getByText('My notes')).toBeInTheDocument()
  rerender(<WrittenFrom bookId="b1" places={[pages(12, 14), note]} shared />)
  expect(screen.queryByRole('button')).toBeNull()
  expect(screen.getByText('Pages 12–14')).toBeInTheDocument()
})

it('says under a block where its text comes from', () => {
  const anchors = [at(pages(12, 14)), base('Cells'), base('Cells')]
  render(<BlockOrigin bookId="b1" block={block({ used_rag: true, had_sources: true }, anchors)} />)
  expect(screen.getByText('Written from')).toBeInTheDocument()
  expect(screen.getByText('Pages 12–14')).toBeInTheDocument()
  expect(screen.getAllByText('Cells (knowledge base)')).toHaveLength(1)
  expect(screen.queryByText(NOTHING)).toBeNull()
})

it('says so where the materials had nothing, and only there', () => {
  const said = (metadata: object, type?: string) => {
    const { container, unmount } = render(<BlockOrigin bookId="b1" block={block(metadata, [], type)} />)
    const text = container.textContent
    unmount()
    return text
  }
  expect(said({ had_sources: true, used_rag: false })).toBe(NOTHING)
  // A book without materials says it once, on its first page.
  expect(said({ had_sources: false, used_rag: false })).toBe('')
  // Written before this was known.
  expect(said({ used_rag: false })).toBe('')
  expect(said({ had_sources: true, used_rag: false, edited_by_user: true })).toBe('')
  expect(said({ had_sources: true, used_rag: false }, 'quiz')).toBe('')
})

it('says it once for a chapter that the materials say nothing about', () => {
  const said = (blocks: Block[], places: SourcePlace[] = [], status = 'ready') => {
    const page = { status, blocks } as Page
    const { container, unmount } = render(<ChapterOrigin bookId="b1" page={page} places={places} />)
    const text = container.textContent
    unmount()
    return text
  }
  const general = block({ had_sources: true, used_rag: false })
  const quiz = block({ had_sources: true, used_rag: false }, [], 'quiz')
  const found = block({ had_sources: true, used_rag: true }, [at(pages(12, 14))])
  expect(said([general, quiz])).toBe(
    'Your materials say nothing about this chapter. It is general knowledge of the model.',
  )
  // One text of it has a source: the others say it themselves.
  expect(said([general, found])).toBe('')
  // The next text may still find one.
  expect(said([general], [], 'generating')).toBe('')
  expect(said([general], [pages(12, 30)])).toBe('Written fromBiochemistry.pdfPages 12–30')
  expect(said([])).toBe('')
})

function chapter(id: string, title: string, places: SourcePlace[] = []): Chapter {
  return {
    id, title, places, learning_objectives: ['Explain it'], content_type: 'theory', source_anchors: [],
    prerequisites: [], page_ids: [], summary: '', order: 0,
  }
}

const CONTENTS = { place: pages(1, 11), title: 'Preface, Table of contents' }
const SUGAR = { place: pages(31, 40), title: 'Glycolysis, Gluconeogenesis, Glycogen…' }

function edit(chapters: Chapter[], left_out = [CONTENTS, SUGAR]) {
  const confirm = vi.fn()
  const spine = { book_id: 'b1', version: 1, updated_at: 0, chapters, left_out } as Spine
  render(<SpineEditor spine={spine} onConfirm={confirm} />)
  const titles = () => screen.getAllByLabelText('Chapter title').map(box => (box as HTMLInputElement).value)
  const confirmed = async (): Promise<Spine> => {
    fireEvent.click(screen.getByText('Confirm spine'))
    await waitFor(() => expect(confirm).toHaveBeenCalled())
    return confirm.mock.calls[0][0]
  }
  return { titles, confirmed, rest: () => screen.queryByRole('region', { name: 'Not in the book' }) }
}

const ENZYMES = chapter('c1', 'Enzymes', [pages(12, 30)])
const LIPIDS = chapter('c2', 'Lipids', [pages(41, 60)])

it('makes a chapter of pages that the outline has missed, where they belong', async () => {
  const { titles, confirmed, rest } = edit([ENZYMES, LIPIDS])
  const row = within(rest()!).getByText(SUGAR.title).closest('li')!
  expect(within(row).getByText('Pages 31–40')).toBeInTheDocument()
  fireEvent.click(within(row).getByRole('button', { name: 'Make it a chapter' }))
  expect(titles()).toEqual(['Enzymes', 'Glycolysis, Gluconeogenesis, Glycogen', 'Lipids'])
  // The title comes from the notes: the learner may want to say it shorter.
  expect(screen.getAllByLabelText('Chapter title')[1]).toHaveFocus()
  expect(within(rest()!).queryByText(SUGAR.title)).toBeNull()
  const { chapters } = await confirmed()
  expect(chapters.map(({ order, places }) => [order, places])).toEqual([
    [0, ENZYMES.places], [1, [SUGAR.place]], [2, LIPIDS.places],
  ])
})

it('gives a removed chapter back as it was typed', async () => {
  const { titles, confirmed, rest } = edit([ENZYMES, LIPIDS], [])
  expect(rest()).toBeNull()
  fireEvent.change(screen.getAllByLabelText('Chapter title')[0], { target: { value: 'Enzyme kinetics' } })
  fireEvent.click(screen.getAllByLabelText('Remove chapter')[0])
  expect(titles()).toEqual(['Lipids'])
  fireEvent.click(within(rest()!).getByRole('button', { name: 'Put it back' }))
  expect(titles()).toEqual(['Enzyme kinetics', 'Lipids'])
  expect(rest()).toBeNull()
  expect((await confirmed()).chapters.map(({ id, order }) => [id, order])).toEqual([['c1', 0], ['c2', 1]])
})

it('offers the pages of a chapter that was made of them again once it is gone', () => {
  const { titles, rest } = edit([ENZYMES], [SUGAR])
  fireEvent.click(within(rest()!).getByRole('button', { name: 'Make it a chapter' }))
  fireEvent.click(screen.getAllByLabelText('Remove chapter')[1])
  // As one row, not as pages and as a chapter.
  expect(within(rest()!).getAllByRole('button', { name: /chapter|back/ })).toHaveLength(1)
  fireEvent.click(within(rest()!).getByRole('button', { name: 'Put it back' }))
  expect(titles()).toEqual(['Enzymes', 'Glycolysis, Gluconeogenesis, Glycogen'])
})

it('says what a chapter without pages is written from, in a book that has pages', () => {
  const HINT = /It names no pages/
  const { rest } = edit([ENZYMES, chapter('c3', 'Mine')], [])
  expect(screen.getAllByText(HINT)).toHaveLength(1)
  expect(screen.getByRole('button', { name: 'Open Biochemistry.pdf · Pages 12–30' })).toBeInTheDocument()
  expect(rest()).toBeNull()
})

it('says nothing about pages in a book without any', () => {
  edit([chapter('c1', 'Enzymes')], [])
  expect(screen.queryByText(/pages/)).toBeNull()
})

it('leads from the head of the outline to what is not in the book', () => {
  const scroll = vi.fn()
  Element.prototype.scrollIntoView = scroll
  edit([ENZYMES])
  fireEvent.click(screen.getByRole('button', { name: 'Some pages of your materials are in no chapter.' }))
  expect(scroll).toHaveBeenCalledWith({ block: 'center' })
})
