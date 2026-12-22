import { readdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { afterEach, describe, expect, it, vi } from 'vitest';

const locales = join(process.cwd(), 'lib/i18n/locales');
const words = (locale: string): Record<string, string> =>
  JSON.parse(readFileSync(join(locales, `${locale}.json`), 'utf8')).deepsteam;

let state: Record<string, unknown> = {};
let locale = 'en-US';
vi.mock('@/lib/store/settings', () => ({
  useSettingsStore: (select: (s: Record<string, unknown>) => unknown) => select(state),
}));
vi.mock('@/lib/hooks/use-i18n', () => ({
  useI18n: () => ({
    t: (key: string, options?: Record<string, string>) =>
      words(locale)[key.replace('deepsteam.', '')].replace(/{{(\w+)}}/g, (_, name) => options?.[name] ?? ''),
  }),
}));

import { DeepSteamConnectionNotice } from '@/components/deepsteam-connection-notice';
import { DEEPSTEAM_SHARED_PROVIDER } from '@/lib/config/deepsteam-connection';

const show = () => renderToStaticMarkup(createElement(DeepSteamConnectionNotice));
const base = {
  providerId: DEEPSTEAM_SHARED_PROVIDER,
  ttsEnabled: false,
  ttsProviderId: 'windows-system-tts',
  ttsProvidersConfig: { 'windows-system-tts': { isServerConfigured: true } },
};

afterEach(() => {
  locale = 'en-US';
});

describe('the classroom notice about the shared connection', () => {
  it('has every sentence in every language', () => {
    const keys = Object.keys(words('zh-CN')).sort();
    for (const file of readdirSync(locales)) {
      const own = words(file.replace('.json', ''));
      expect(Object.keys(own).sort(), file).toEqual(keys);
      expect(own.narration, file).toContain('{{mode}}');
      if (!/^(zh|ja)/.test(file)) expect(Object.values(own).join(''), file).not.toMatch(/[\u4e00-\u9fff]/);
    }
  });

  it('follows the language of the page', () => {
    state = {
      ...base,
      deepsteamConnection: {
        provider_label: 'My relay', model: 'm-1', route: 'apikey',
        text: { verified: true }, vision: { verified: false, configured: true },
      },
    };
    const english = show();
    expect(english).toContain('My relay · m-1 · API key');
    expect(english).toContain('Narration: Off');
    expect(english).not.toMatch(/[\u4e00-\u9fff]/);
    locale = 'zh-CN';
    expect(show()).toContain('文本连接已验证 · 图片输入已配置（待实测）');
  });

  it('puts its own reason into words and keeps a sentence from the service', () => {
    state = { ...base, deepsteamConnectionError: 'deepsteam.unavailable' };
    expect(show()).toContain('The current connection could not be read.');
    state = { ...base, deepsteamConnectionError: '请先连接模型。' };
    expect(show()).toContain('请先连接模型。');
  });
});
