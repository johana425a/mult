import { describe, expect, it } from 'vitest';
import { localeForVisit } from '@/lib/hooks/use-i18n';

const visit = (picked: string | null, app: string | null, lastApp: string | null) =>
  localeForVisit({ picked, app, lastApp }, 'ja');

describe('the language DeepSteam opens a page with', () => {
  it('is used when nothing was picked here, and kept on the pages after it', () => {
    expect(visit(null, 'en', null)).toEqual({ locale: 'en-US', keepPicked: true });
    expect(visit(null, 'zh', null).locale).toBe('zh-CN');
    expect(visit(null, null, 'en').locale).toBe('en-US');
  });

  it('gives way to a language picked in the menu of this app', () => {
    expect(visit('fr-FR', 'zh', null)).toEqual({ locale: 'fr-FR', keepPicked: true });
    expect(visit('fr-FR', 'zh', 'zh').locale).toBe('fr-FR');
    expect(visit('fr-FR', null, 'zh').locale).toBe('fr-FR');
  });

  it('wins again once the learner changes it in DeepSteam', () => {
    expect(visit('fr-FR', 'en', 'zh')).toEqual({ locale: 'en-US', keepPicked: false });
  });
});
