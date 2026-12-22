import React from 'react'
import { render } from '@testing-library/react'
import i18n from 'i18next'
import { beforeAll, describe, expect, it, vi } from 'vitest'

import { ConnectionSummary } from '@/components/education/ConnectionSummary'
import type { ModelConnection } from '@/lib/model-connection'
import zh from '@/locales/zh/standalone.json'

vi.mock('next/link', () => ({ default: ({ children, ...rest }: { children: React.ReactNode; href: string }) => <a {...rest}>{children}</a> }))

const connection: ModelConnection = {
  selection: 'native', managed: true, provider: 'custom', provider_label: '硅基流动', model: 'qwen', route: 'native',
  text: { verified: false }, vision: { verified: false }, targets: { learning: 'selected', classroom: 'selected' },
  narration: { enabled: false, mode: 'local', configured: false, provider: '', model: '', voice: '' },
}
const shown = (change: Partial<ModelConnection> = {}) => render(<ConnectionSummary connection={{ ...connection, ...change }} />).container.textContent || ''

beforeAll(async () => {
  await i18n.init({ lng: 'zh', resources: { zh: { deepsteam: zh } }, ns: ['deepsteam'], defaultNS: 'deepsteam', nsSeparator: false, keySeparator: false })
})

describe('the current connection on the classroom pages', () => {
  it('does not call the learner\'s working model unverified text when nothing ever checks it', () => {
    expect(shown()).not.toContain('文本')
    expect(shown({ route: 'apikey' })).toMatch(/文本 待验证/)
    expect(shown({ text: { verified: true } })).toMatch(/文本 已验证/)
  })

  it('says whether the model has read the test picture', () => {
    expect(shown()).toMatch(/读图 待验证/)
    expect(shown({ vision: { verified: true } })).toMatch(/读图 已验证/)
  })
})
