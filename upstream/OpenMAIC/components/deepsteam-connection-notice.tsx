'use client';

import { useI18n } from '@/lib/hooks/use-i18n';
import { useSettingsStore } from '@/lib/store/settings';
import { DEEPSTEAM_SHARED_PROVIDER, deepsteamConnectionLabel } from '@/lib/config/deepsteam-connection';

/** Explain the actual classroom connection and separate narration capabilities. */
export function DeepSteamConnectionNotice({ compact = false }: { compact?: boolean }) {
  const providerId = useSettingsStore(s => s.providerId);
  const connection = useSettingsStore(s => s.deepsteamConnection);
  const error = useSettingsStore(s => s.deepsteamConnectionError);
  const ttsEnabled = useSettingsStore(s => s.ttsEnabled);
  const ttsProviderId = useSettingsStore(s => s.ttsProviderId);
  const ttsConfig = useSettingsStore(s => s.ttsProvidersConfig);
  const { t } = useI18n();
  if (providerId !== DEEPSTEAM_SHARED_PROVIDER) return null;
  // The service sends a finished sentence; this app's own reason is a key.
  const problem = error?.startsWith('deepsteam.') ? t(error) : error;
  const vision = connection?.vision.verified ? 'visionVerified' : connection?.vision.configured ? 'visionConfigured' : 'visionPending';
  const mode = !ttsEnabled ? 'narrationOff' : ttsProviderId === 'windows-system-tts' ? 'narrationWindows'
    : ttsProviderId === 'browser-native-tts' ? 'narrationBrowser' : 'narrationOther';
  return <div className={compact ? 'max-w-72 text-[11px] text-muted-foreground' : 'px-4 pb-3 text-xs text-muted-foreground'} role="status">
    <div>{connection ? deepsteamConnectionLabel(connection, t) : problem || t('deepsteam.reading')}</div>
    {!compact && <div className="mt-1 flex flex-wrap items-center gap-2">
      <span>{t(connection?.text.verified ? 'deepsteam.textVerified' : 'deepsteam.textPending')} · {t(`deepsteam.${vision}`)}</span>
      <span>{t('deepsteam.narration', { mode: t(`deepsteam.${mode}`) })}</span>
      {(!ttsEnabled || ttsProviderId === 'browser-native-tts') && ttsConfig['windows-system-tts']?.isServerConfigured &&
        <button type="button" className="underline underline-offset-2" onClick={() => {
          const settings = useSettingsStore.getState();
          settings.setTTSProvider('windows-system-tts'); settings.setTTSVoice('auto-zh'); settings.setTTSEnabled(true);
        }}>{t('deepsteam.enableNarration')}</button>}
      <span>{t('deepsteam.mediaHint')}</span>
    </div>}
  </div>;
}
