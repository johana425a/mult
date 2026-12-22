import { expect, test, vi } from 'vitest';
import { useSettingsStore } from '../lib/store/settings';
import { buildUsableFallbackOrder } from '../lib/store/settings-validation';

// Talks to the running DeepSteam app on 127.0.0.1:3793. vitest.experience.config.ts
// enables it; the offline default suite reports it as skipped instead of failing.
const liveApp = process.env.DEEPSTEAM_LIVE_TESTS === '1';

test.skipIf(!liveApp)('real local provider metadata is accepted by the classroom store', async () => {
  const response = await fetch('http://127.0.0.1:3793/api/server-providers');
  expect(response.ok).toBe(true);
  const data = await response.json();
  vi.stubGlobal('fetch', async () => Response.json(data));
  try {
    await useSettingsStore.getState().fetchServerProviders();
    expect(useSettingsStore.getState().deepsteamConnectionError).toBeUndefined();
    expect(useSettingsStore.getState().deepsteamConnection?.model).toBe('gpt-6.1-sol');
    expect(useSettingsStore.getState().pdfProvidersConfig['deepsteam-local']).toBeDefined();
  } finally { vi.unstubAllGlobals(); }
});

test('a missing old provider entry does not hide valid or re-enable disabled providers', () => {
  const config = { missing: undefined, ready: { isServerConfigured: true },
    off: { isServerConfigured: true, serverDisabled: true },
    disabled: { apiKey: 'test', enabled: false } };
  // `missing: undefined` models a stale persisted entry the declared type forbids.
  type FallbackConfig = Parameters<typeof buildUsableFallbackOrder>[0];
  expect(buildUsableFallbackOrder(config as unknown as FallbackConfig)).toEqual(['ready']);
});
