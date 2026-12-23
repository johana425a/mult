// DeepSteam: which reader opens the learner's material. The reader of the app takes Word, PowerPoint, pictures and scans.
// Since an update in October 2026 every start had put a plain PDF reader in its place, whatever the learner had chosen.
import { NextRequest } from 'next/server';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { POST as extractDocument } from '@/app/api/extract-document/route';
import { getAcceptStringForProviders } from '@/lib/document/mime';
import { documentReaderName, isDocumentReaderReady } from '@/lib/pdf/constants';
import type { PDFProviderId } from '@/lib/pdf/types';
import { useSettingsStore } from '@/lib/store/settings';

type Settings = ReturnType<typeof useSettingsStore.getState>;
const first = useSettingsStore.getState();
const merge = useSettingsStore.persist.getOptions().merge!;
/** The settings after a start that finds `stored` on the disk. */
const started = (stored: Partial<Settings>) => merge(stored, first) as Settings;
/** The settings after the app told the classroom which services it has. */
async function synced(state: Settings, pdf: Record<string, object> = {}): Promise<Settings> {
  useSettingsStore.setState(state, true);
  vi.stubGlobal('fetch', async () => Response.json({ providers: {}, tts: {}, asr: {}, pdf, image: {}, video: {}, webSearch: {} }));
  await useSettingsStore.getState().fetchServerProviders();
  return useSettingsStore.getState();
}
afterEach(() => { vi.unstubAllGlobals(); useSettingsStore.setState(first, true); });
const withKeys = (id: PDFProviderId, keys: object) => ({ ...first.pdfProvidersConfig, [id]: { ...first.pdfProvidersConfig[id], ...keys } });

describe('the reader of the learner\'s material', () => {
  it('is the one of the app, which takes Word, PowerPoint and pictures', async () => {
    expect(first.pdfProviderId).toBe('deepsteam-local');
    expect((await synced(first)).pdfProviderId).toBe('deepsteam-local');
    const accepted = getAcceptStringForProviders([first.pdfProviderId, 'plain-text']);
    for (const kind of ['.docx', '.pptx', '.pdf', '.png', '.txt', '.md', '.csv']) expect(accepted).toContain(kind);
  });

  it('leaves text files to the text reader, which knows the encoding of older Chinese programs', async () => {
    const lesson = '第三讲 米氏常数', gb18030 = Buffer.from('b5dac8fdbdb220c3d7cacfb3a3cafd', 'hex');
    const files: [string, string, Uint8Array][] = [['a.txt', 'text/plain', gb18030], ['a.csv', 'text/csv', gb18030],
      ['a.md', 'text/markdown', Buffer.from(lesson)], ['a.txt', 'text/plain', Buffer.from(`\ufeff${lesson}`, 'utf16le')]];
    for (const [name, type, bytes] of files) {
      const form = new FormData();
      form.append('file', new File([new Uint8Array(bytes)], name, { type }));
      form.append('providerId', first.pdfProviderId);
      const answer = await (await extractDocument(new NextRequest('http://localhost/api/extract-document', { method: 'POST', body: form }))).json();
      expect(answer.data?.text, `${name} ${JSON.stringify(answer)}`).toContain(lesson);
    }
  });

  it('comes back where an earlier version had put the plain PDF reader by itself', async () => {
    expect(started({ pdfProviderId: 'unpdf' }).pdfProviderId).toBe('deepsteam-local');
    expect((await synced(started({ pdfProviderId: 'unpdf', autoConfigApplied: false }), { mineru: {}, 'mineru-cloud': {} })).pdfProviderId).toBe('deepsteam-local');
  });

  it('stays the one that the learner chose, over a restart too', async () => {
    useSettingsStore.getState().setPDFProvider('unpdf');
    const { pdfProviderId, pdfReaderChosen } = await synced(useSettingsStore.getState());
    expect(pdfProviderId).toBe('unpdf');
    expect((await synced(started({ pdfProviderId, pdfReaderChosen }))).pdfProviderId).toBe('unpdf');
  });

  it('is never one that sends files away unless the learner chose it and gave its keys', async () => {
    const pdfProvidersConfig = withKeys('alidocmind', { accessKeyId: 'made-up', accessKeySecret: 'made-up' });
    expect((await synced(started({ pdfProvidersConfig }))).pdfProviderId).toBe('deepsteam-local');
    expect((await synced(started({ pdfProvidersConfig, pdfProviderId: 'alidocmind' }))).pdfProviderId).toBe('alidocmind');
    expect((await synced(started({ pdfProviderId: 'alidocmind' }))).pdfProviderId).toBe('deepsteam-local');
    expect(started({ pdfProviderId: 'mineru-cloud', pdfProvidersConfig: withKeys('mineru-cloud', { apiKey: 'made-up' }) }).pdfProviderId).toBe('deepsteam-local');
    expect(isDocumentReaderReady('mineru', { isServerConfigured: true })).toBe(false);
  });

  it('is named in the language of the page', () => {
    expect(documentReaderName('deepsteam-local', key => `[${key}]`)).toBe('[deepsteam.localReader]');
    expect(documentReaderName('alidocmind', key => `[${key}]`)).toBe('AliDocMind');
  });
});
