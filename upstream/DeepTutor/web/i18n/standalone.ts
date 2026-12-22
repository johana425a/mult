import i18n from 'i18next';
import { useTranslation } from 'react-i18next';

const scope = { ns: 'deepsteam', nsSeparator: false, keySeparator: false } as const;

/** Product integration copy shares the current UI locale without changing IDs. */
export function standaloneCopy(text: string, values?: Record<string, string | number>): string {
  return i18n.t(text, { ...scope, defaultValue: text, ...values });
}

/** Whether the product integration copy owns this exact text. */
export function hasStandaloneCopy(text: string): boolean {
  return i18n.exists(text, scope);
}

/** Subscribe component rendering to language changes, including helper labels. */
export function useStandaloneCopy(): void {
  useTranslation('deepsteam');
}
