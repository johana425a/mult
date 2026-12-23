import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'

const uploadMaterial = vi.hoisted(() => vi.fn())
vi.mock('@/lib/reading-api', () => ({ uploadMaterial }))
vi.mock('@/hooks/useTopicSourceLibrary', async original => ({
  ...(await original<typeof import('@/hooks/useTopicSourceLibrary')>()),
  useTopicSourceLibrary: () => ({
    library: { readings: [], books: [], notebooks: [], knowledgeBases: [], chats: [], questionSets: [], drafts: [], partners: [], failures: [] },
    loading: false, candidates: [], childLists: {}, loadChildren: vi.fn(), refresh,
  }),
}))
vi.mock('@/hooks/useMaterialProgress', () => ({ useMaterialProgress: () => new Map() }))
vi.mock('next/navigation', () => ({
  useSearchParams: () => new URLSearchParams(), useRouter: () => ({ push: vi.fn() }), usePathname: () => '/',
}))
const refresh = vi.fn()

import { SourcesStep } from '@/components/space/learning/TopicWizardSteps'
import { useMaterialPicker } from '@/hooks/useMaterialPicker'
import { initI18n } from '@/i18n/init'
import { ReadingImportError } from '@/lib/reading-notes'

initI18n('en')
const seen = vi.fn()

function Form({ limit = 3, onChosen }: { limit?: number; onChosen?: () => void }) {
  const { picker, picked, pending } = useMaterialPicker('test', { limit, onChosen })
  seen({ picked: picked.map(item => [item.kind, item.sourceId, item.label]), pending })
  return <SourcesStep {...picker} />
}

const now = () => seen.mock.calls.at(-1)![0]
const file = (name: string, type = 'application/pdf') => new File(['x'], name, { type })
const material = (id: string, name: string) => ({
  material_id: id, title: '', filename: name, render_mode: 'pdf', unit_count: 12,
})
const give = (...files: File[]) => fireEvent.change(screen.getByLabelText('Upload files', { selector: 'input' }), { target: { files } })

beforeEach(() => {
  uploadMaterial.mockReset()
  refresh.mockReset()
  seen.mockReset()
})

it('puts a file of this computer into the library and chooses it', async () => {
  window.history.replaceState({}, '', '/learning/mastery?dt_workspace=lesson')
  let finish = (_: unknown) => {}
  uploadMaterial.mockReturnValueOnce(new Promise(resolve => { finish = resolve }))
  const onChosen = vi.fn()
  render(<Form onChosen={onChosen} />)
  give(file('Enzymes.pdf'))
  expect(await screen.findByText('Enzymes.pdf · Being added…')).toBeInTheDocument()
  expect(now().pending).toBe(true)
  await act(async () => finish(material('rm_1', 'Enzymes.pdf')))
  expect(now()).toEqual({ picked: [['reading', 'rm_1', 'Enzymes.pdf']], pending: false })
  expect(screen.queryByText(/Being added/)).not.toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Remove Enzymes.pdf' })).toBeInTheDocument()
  expect(refresh).toHaveBeenCalledOnce()
  expect(onChosen).toHaveBeenCalledOnce()
})

it('goes on with the other files when one is refused, and says why', async () => {
  uploadMaterial
    .mockResolvedValueOnce(material('rm_1', 'a.pdf'))
    .mockRejectedValueOnce(new ReadingImportError('locked'))
    .mockResolvedValueOnce(material('rm_2', 'c.pdf'))
  render(<Form />)
  give(file('a.pdf'), file('b.pdf'), file('talk.mp3', 'audio/mpeg'), file('c.pdf'))
  await waitFor(() => expect(now().pending).toBe(false))
  expect(now().picked.map(([, id]: string[]) => id)).toEqual(['rm_1', 'rm_2'])
  expect(screen.getByText(/^b\.pdf · This file is protected with a password/)).toBeInTheDocument()
  expect(screen.getByText(/^talk\.mp3 · Add audio and video in Immersive Reading/)).toBeInTheDocument()
  expect(uploadMaterial).toHaveBeenCalledTimes(3)
  // The next files take the place of what was said about these.
  uploadMaterial.mockResolvedValueOnce(material('rm_3', 'd.pdf'))
  give(file('d.pdf'))
  await waitFor(() => expect(now().picked).toHaveLength(3))
  expect(screen.queryByText(/protected with a password/)).not.toBeInTheDocument()
})

it('takes dropped files, and no more than can be chosen', async () => {
  uploadMaterial.mockImplementation(async (given: File) => material(`rm_${given.name}`, given.name))
  render(<Form limit={2} />)
  const area = screen.getByRole('tablist').parentElement!
  fireEvent.drop(area, { dataTransfer: { files: [file('a.pdf'), file('b.pdf'), file('c.pdf')] } })
  await waitFor(() => expect(now().pending).toBe(false))
  expect(now().picked).toHaveLength(2)
  expect(screen.getByText(/^2 materials are the most that can be chosen/)).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Upload files' })).toBeDisabled()
})
