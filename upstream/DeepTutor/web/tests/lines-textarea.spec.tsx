import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import { initI18n } from '@/i18n/init'
import SpineEditor from '@/app/(workspace)/learning/books/components/SpineEditor'
import CourseSyllabus from '@/components/courses/CourseSyllabus'
import type { Spine } from '@/lib/book-types'
import type { CourseState } from '@/lib/courses-api'

initI18n('en')
vi.mock('@/lib/book-api', () => ({
  bookApi: { blockTypes: () => Promise.resolve({ block_types: [] }), estimateBasis: () => Promise.resolve({ basis: {} }) },
}))

const spine = {
  book_id: 'b', version: 1, updated_at: 0,
  chapters: [{ id: 'c1', title: 'Enzymes', learning_objectives: ['Explain Km'], content_type: 'theory', source_anchors: [], prerequisites: [], page_ids: [], summary: '', order: 0 }],
} as unknown as Spine

it('lets a learner add an objective and write several words in it', async () => {
  const confirm = vi.fn()
  render(<SpineEditor spine={spine} onConfirm={confirm} />)
  const box = screen.getByLabelText('Learning objectives (one per line)') as HTMLTextAreaElement
  // One key after the other, as a browser reports them.
  for (const key of '\nCompare  inhibitors ') fireEvent.change(box, { target: { value: box.value + key } })
  expect(box.value).toBe('Explain Km\nCompare  inhibitors ')
  fireEvent.click(screen.getByText('Confirm spine'))
  await waitFor(() => expect(confirm).toHaveBeenCalled())
  expect(confirm.mock.calls[0][0].chapters[0].learning_objectives).toEqual(['Explain Km', 'Compare  inhibitors'])
})

it('keeps the wishes for the writing apart from what readers see', async () => {
  const confirm = vi.fn()
  const chapters = [{ ...spine.chapters[0], summary: 'How enzymes work.', author_notes: '600 words, two exercises' }]
  render(<SpineEditor spine={{ ...spine, chapters }} onConfirm={confirm} />)
  const wishes = screen.getByLabelText('Wishes for the writing')
  expect(wishes).toHaveValue('600 words, two exercises')
  expect(screen.getByLabelText('Chapter summary')).toHaveValue('How enzymes work.')
  fireEvent.change(wishes, { target: { value: '600 words' } })
  fireEvent.click(screen.getByText('Confirm spine'))
  await waitFor(() => expect(confirm).toHaveBeenCalled())
  expect(confirm.mock.calls[0][0].chapters[0]).toMatchObject({ summary: 'How enzymes work.', author_notes: '600 words' })
})

it('does not build a book from which every chapter was removed', () => {
  render(<SpineEditor spine={spine} onConfirm={vi.fn()} />)
  fireEvent.click(screen.getByLabelText('Remove chapter'))
  expect(screen.getByText('Confirm spine').closest('button')).toBeDisabled()
})

it('reads the signs of a Chinese keyboard in a syllabus', async () => {
  const save = vi.fn().mockResolvedValue(undefined)
  const { container } = render(<CourseSyllabus state={{ syllabus: { units: [] } } as unknown as CourseState} onSave={save} onToggle={vi.fn()} />)
  if (!container.querySelector('textarea')) fireEvent.click(screen.getAllByRole('button')[0])
  fireEvent.change(container.querySelector('textarea')!, { target: { value: '酶动力学｜米氏方程，抑制剂、活化能' } })
  fireEvent.click(screen.getByText('Save'))
  await waitFor(() => expect(save).toHaveBeenCalledWith([{ title: '酶动力学', topics: ['米氏方程', '抑制剂', '活化能'] }]))
})
