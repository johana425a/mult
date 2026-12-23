import { fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { WorkspaceContextMenu } from '@/components/ui/WorkspaceContextMenu'

const box = (left: number, top: number, width: number, height: number) =>
  ({ left, top, width, height, right: left + width, bottom: top + height, x: left, y: top }) as DOMRect

/** A row from `left` to `right`; its button stands at the end, 24 px wide. */
function row(left: number, right: number) {
  vi.spyOn(HTMLElement.prototype, 'offsetWidth', 'get').mockReturnValue(208)
  vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(function (this: HTMLElement) {
    if (this.getAttribute('aria-haspopup') === 'menu') return box(right - 28, 438, 24, 24)
    // The menu grows into place: its box is smaller than its layout at first.
    if (this.getAttribute('role') === 'menu') return box(0, 0, 200, 72)
    return box(left, 430, right - left, 72)
  })
  render(<WorkspaceContextMenu label="Manage lesson" items={[{ id: 'open', label: 'Open', onSelect: () => {} }]}><p>Lesson</p></WorkspaceContextMenu>)
}

beforeEach(() => { vi.stubGlobal('innerWidth', 1320); vi.stubGlobal('innerHeight', 900) })
afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals() })

it('opens beside its button in a row as wide as the page', () => {
  row(258, 1264)
  fireEvent.click(screen.getByRole('button', { name: 'Manage lesson' }))
  // The menu ends where the button ends. It used to start where the row starts.
  expect(screen.getByRole('menu')).toHaveStyle({ left: `${1264 - 4 - 208}px`, top: '466px' })
})

it('stays on the screen in the narrow row of the sidebar', () => {
  row(8, 200)
  fireEvent.click(screen.getByRole('button', { name: 'Manage lesson' }))
  expect(screen.getByRole('menu')).toHaveStyle({ left: '8px' })
})

it('opens at the pointer on a right click', () => {
  row(258, 1264)
  fireEvent.contextMenu(screen.getByText('Lesson'), { clientX: 500, clientY: 450 })
  expect(screen.getByRole('menu')).toHaveStyle({ left: '500px', top: '450px' })
})
