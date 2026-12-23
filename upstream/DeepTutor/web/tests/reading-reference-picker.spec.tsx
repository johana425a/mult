import React from 'react'
import { fireEvent, render, screen, within } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'

import ReadingReferencePicker from '@/components/chat/ReadingReferencePicker'
import { initI18n } from '@/i18n/init'
import type { MaterialDetail, OutlineRow } from '@/lib/reading-api'
import type { SelectedReadingReference } from '@/lib/reading-references'

/** Choosing pages of a textbook for a message: one tick for each page was the only way. */
initI18n('zh')

const chapter = (title: string, locator: number, level = 1): OutlineRow => ({ title, locator, level, synthesised: false })
const document = (id: string, title: string, more: Partial<MaterialDetail>): MaterialDetail => ({
  material_id: id, title, filename: `${title}.pdf`, unit: 'page', unit_count: 300, revision: 1, outline: [],
  outline_text: '', unit_refs: [], mime: 'application/pdf', byte_size: 1, char_count: 1, created_at: 1,
  has_raw_view: true, render_mode: 'pdf', extractor: 'pdf-on-demand', annotation_count: 0, ...more,
})
const textbook = document('aaaaaaaaaaaaaaaa', '生物化学', {
  outline: [
    chapter('第一章 蛋白质', 5), chapter('第二章 酶', 40), chapter('2.1 酶动力学', 41, 2), chapter('2.2 抑制剂', 55, 2),
    chapter('第三章 核酸', 70), chapter('第四章 糖代谢', 200),
  ],
})
const slides = document('bbbbbbbbbbbbbbbb', '糖酵解', {
  unit: 'slide', unit_count: 3, unit_refs: [{ locator: 2, title: '己糖激酶', source_href: '' }],
})
const plain = document('cccccccccccccccc', '讲义', { unit_count: 12 })
vi.mock('@/lib/reading-api', async original => ({
  ...(await original<typeof import('@/lib/reading-api')>()),
  listMaterials: async () => [textbook, slides, plain],
  getMaterial: async (id: string) => [textbook, slides, plain].find(row => row.material_id === id)!,
}))

const onApply = vi.fn()
const open = async (title: string, chosen: SelectedReadingReference[] = []) => {
  render(<ReadingReferencePicker open initialReferences={chosen} onClose={vi.fn()} onApply={onApply} />)
  fireEvent.click(await screen.findByRole('button', { name: new RegExp(`^${title}`) }))
  await screen.findByRole('heading', { name: title })
}
const field = () => screen.getByRole('textbox', { name: '页码（共 300 页）' })
const write = (text: string) => fireEvent.change(field(), { target: { value: text } })
const row = (name: RegExp | string) => screen.getByRole('checkbox', { name })
/** What a message would take along: a document and its pages. */
const applied = () => {
  fireEvent.click(screen.getByRole('button', { name: '应用' }))
  return (onApply.mock.lastCall![0] as SelectedReadingReference[]).map(item => [item.materialTitle, item.units.map(unit => unit.locator)])
}
const upTo = (first: number, last: number) => Array.from({ length: last - first + 1 }, (_, index) => first + index)

beforeEach(() => onApply.mockReset())

it('takes a chapter with all its pages', async () => {
  await open('生物化学')
  expect(row(/^第二章 酶/)).toHaveTextContent('第 40–69 页')
  expect(row(/^第四章 糖代谢/)).toHaveTextContent('第 200–300 页')
  // A section may end on the page where the next one begins.
  expect(row(/^2.1 酶动力学/)).toHaveTextContent('第 41–55 页')
  fireEvent.click(row(/^2.1 酶动力学/))
  expect(row(/^2.1 酶动力学/)).toBeChecked()
  expect(row(/^第二章 酶/)).toBePartiallyChecked()
  expect(field()).toHaveValue('41–55')
  fireEvent.click(row(/^第二章 酶/))
  expect(applied()).toEqual([['生物化学', [...upTo(41, 55), 40, ...upTo(56, 69)]]])
  fireEvent.click(row(/^第二章 酶/))
  expect(field()).toHaveValue('')
})

it('takes the pages that are written into the field', async () => {
  await open('生物化学')
  write('第 12 页到第 14 页，45、290-999')
  expect(applied()).toEqual([['生物化学', [12, 13, 14, 45, ...upTo(290, 300)]]])
  expect(row(/^第二章 酶/)).toBePartiallyChecked()
  // What was written stays until the learner is done with it.
  expect(field()).toHaveValue('第 12 页到第 14 页，45、290-999')
  fireEvent.blur(field())
  expect(field()).toHaveValue('12–14、45、290–300')
  write('')
  expect(applied()).toEqual([])
})

it('says so when a message cannot take all of it', async () => {
  await open('生物化学')
  write('1-100')
  expect(screen.queryByRole('alert')).toBeNull()
  write('101-250')
  expect(screen.getByRole('alert')).toHaveTextContent('一条消息最多带 100 页（节），多出来的没有选上。')
  expect(applied()).toEqual([['生物化学', upTo(101, 200)]])
})

it('lists the pages of a document without chapters, and slides by their titles', async () => {
  await open('讲义', [{ materialId: slides.material_id, revision: 1, materialTitle: '糖酵解', unit: 'slide', units: [{ locator: 1, title: '' }] }])
  expect(screen.getAllByRole('checkbox')).toHaveLength(12)
  // A page without a name of its own says its place once.
  expect(row('第 3 页')).toHaveTextContent(/^第 3 页$/)
  fireEvent.click(row('第 3 页'))
  fireEvent.click(screen.getByRole('button', { name: /^糖酵解/ }))
  await screen.findByRole('heading', { name: '糖酵解' })
  expect(screen.queryByRole('textbox', { name: /页码/ })).toBeNull()
  expect(row(/^己糖激酶/)).not.toBeChecked()
  fireEvent.click(row(/^己糖激酶/))
  expect(applied()).toEqual([['糖酵解', [1, 2]], ['讲义', [3]]])
  const list = within(screen.getByRole('complementary'))
  expect(list.getByRole('button', { name: /^生物化学/ })).toHaveTextContent('300 页')
  expect(list.getByRole('button', { name: /^糖酵解/ })).toHaveTextContent('3 节')
})
