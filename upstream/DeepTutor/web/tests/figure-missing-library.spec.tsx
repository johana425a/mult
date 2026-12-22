import { act, fireEvent, render, screen } from '@testing-library/react'
import { expect, it } from 'vitest'
import { initI18n } from '@/i18n/init'
import VisualizationViewer from '@/components/visualize/VisualizationViewer'
import { extractVisualizeResult } from '@/lib/visualize-types'

initI18n('en')

const figure = (code: string) =>
  extractVisualizeResult({ render_type: 'html', response: '', code: { language: 'html', content: code }, analysis: {}, review: {} })!
const missing = (frame: HTMLIFrameElement) =>
  act(() => { window.dispatchEvent(new MessageEvent('message', { data: { type: 'dt:visualize-missing' }, source: frame.contentWindow })) })

it('says that a component could not be downloaded and loads the figure again', () => {
  const page = (text: string) => <VisualizationViewer result={figure(`<html><head></head><body>${text}</body></html>`)} />
  const { rerender } = render(page('one'))
  const frame = screen.getByTitle('HTML visualization') as HTMLIFrameElement
  expect(screen.queryByRole('status')).toBeNull()
  missing(frame)
  expect(screen.getByRole('status')).toHaveTextContent('could not be downloaded')
  frame.srcdoc = ''
  fireEvent.click(screen.getByText('Try again'))
  expect(frame.srcdoc).toContain('one')
  expect(screen.queryByRole('status')).toBeNull()
  // A message about the last figure says nothing about the next one.
  missing(frame)
  rerender(page('two'))
  expect(screen.queryByRole('status')).toBeNull()
})
