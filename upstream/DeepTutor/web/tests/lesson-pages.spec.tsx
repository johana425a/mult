import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'

const push = vi.hoisted(() => vi.fn())
const place = vi.hoisted(() => vi.fn())
vi.mock('next/navigation', () => ({
  useRouter: () => ({ push }), usePathname: () => '/learning/mastery/p1', useSearchParams: () => new URLSearchParams(),
}))
vi.mock('next/dynamic', () => ({
  default: () => ({ source }: { source: { filename: string; page?: number } }) => (
    <div role="dialog" aria-label={`${source.filename} at ${source.page}`} />
  ),
}))
vi.mock('@/lib/material-places', () => ({ placeOfMaterial: place }))

import PdfPreview from '@/components/chat/preview/previewers/PdfPreview'
import { TaughtFrom } from '@/components/space/learning/TaughtFrom'
import { initI18n } from '@/i18n/init'
import type { ObjectivePlace } from '@/lib/learning-api'

const pages = (name: string, first: string[], last: string[], label = ''): ObjectivePlace => ({
  name, label, first, last,
  source: { id: name, kind: 'workspace_file', source_id: name, label: name, position: 0, available: true, metadata: {}, created_at: 0 },
})

beforeEach(async () => {
  vi.clearAllMocks()
  initI18n('zh')
})

it('names the pages that a knowledge point is taught from', () => {
  render(<TaughtFrom pathId="p1" places={[
    pages('生物化学.pdf', ['page', '12'], ['page', '14'], 'pages 12–14'),
    pages('讲义.pptx', ['slide', '3'], ['slide', '3'], 'slide 3'),
    pages('笔记.md', ['section', '酶', '2'], ['section', '辅酶', '4'], '酶 – 辅酶'),
    pages('录音稿.txt', ['passage', '7'], ['passage', '9']),
  ]} />)
  expect(screen.getAllByRole('button').map(button => button.textContent)).toEqual([
    '生物化学.pdf第 12–14 页', '讲义.pptx第 3 张幻灯片', '笔记.md酶 – 辅酶', '录音稿.txt',
  ])
  expect(screen.getByRole('button', { name: '打开 生物化学.pdf · 第 12–14 页' })).toBeInTheDocument()
})

it('opens a material at the first of these pages', async () => {
  const book = pages('生物化学.pdf', ['page', '12'], ['page', '14'])
  const notes = pages('笔记.md', ['section', '酶', '2'], ['section', '酶', '2'], '酶')
  render(<TaughtFrom pathId="p1" places={[book, notes]} />)
  place.mockResolvedValueOnce({ file: { filename: '生物化学.pdf', mimeType: 'application/pdf', url: '/x', size: 1, page: 12 } })
  fireEvent.click(screen.getByRole('button', { name: /生物化学/ }))
  expect(await screen.findByRole('dialog', { name: '生物化学.pdf at 12' })).toBeInTheDocument()
  expect(place).toHaveBeenCalledWith('p1', book.source, book)
  place.mockResolvedValueOnce({ route: '/learning/reading/rw_1' })
  fireEvent.click(screen.getByRole('button', { name: /笔记/ }))
  await waitFor(() => expect(push).toHaveBeenCalledWith(expect.stringContaining('/learning/reading/rw_1')))
  expect(place).toHaveBeenLastCalledWith('p1', notes.source, notes)
})

it('shows a PDF from the page that was asked for', () => {
  const { rerender } = render(<PdfPreview url="/files/a.pdf" filename="a.pdf" page={12} />)
  expect(screen.getByTitle('a.pdf')).toHaveAttribute('src', '/files/a.pdf#page=12&navpanes=0')
  rerender(<PdfPreview url="/files/a.pdf" filename="a.pdf" />)
  expect(screen.getByTitle('a.pdf')).toHaveAttribute('src', '/files/a.pdf#navpanes=0')
})
