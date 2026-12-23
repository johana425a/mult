import { readdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { afterEach, expect, it, vi } from 'vitest';

vi.mock('react', () => ({
  useRef: (initial: unknown) => ({ current: initial }),
  useState: (initial: unknown) => [initial, vi.fn()],
  useCallback: (callback: unknown) => callback,
  useEffect: () => {},
}));
vi.mock('../lib/store/settings', () => ({
  useSettingsStore: {
    getState: () => ({ asrProviderId: 'browser-native', asrLanguage: 'zh-CN', asrProvidersConfig: {} }),
  },
}));
vi.mock('../lib/i18n/config', () => ({ default: { t: (key: string) => key } }));
import { useAudioRecorder } from '../lib/hooks/use-audio-recorder';

afterEach(() => vi.unstubAllGlobals());

// Electron has the browser's speech interface without a service behind it: it
// always ends in "network", also when the network is fine.
it('says how to get speech recognition instead of blaming the network', async () => {
  let recognition: { onerror?: (event: { error: string }) => void } = {};
  vi.stubGlobal('window', {
    webkitSpeechRecognition: class {
      onerror?: (event: { error: string }) => void;
      constructor() {
        recognition = this;
      }
      start() {}
      abort() {}
    },
  });
  const onError = vi.fn();
  await useAudioRecorder({ onError }).startRecording();
  recognition.onerror?.({ error: 'network' });
  expect(onError).toHaveBeenCalledWith('deepsteam.speechNeedsService');
});

it('has these words in every language', () => {
  const locales = join(process.cwd(), 'lib/i18n/locales');
  for (const file of readdirSync(locales)) {
    const { deepsteam } = JSON.parse(readFileSync(join(locales, file), 'utf8'));
    expect(deepsteam.speechNeedsService, file).toContain('DeepSteam');
  }
});
