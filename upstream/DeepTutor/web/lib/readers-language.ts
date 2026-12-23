/**
 * Whether a model's working notes are written in the language of the interface.
 *
 * Many models think in English whatever the learner writes. In the Chinese
 * interface the activity list opened such notes while they were written and
 * previewed them afterwards, a wall of English above a Chinese answer. They now
 * stay folded behind their label (ADR 0105); a click still opens them.
 *
 * Notes in Chinese are full of names such as ATP or Krebs, and notes in English
 * quote the learner's question, so what stands in quotation marks does not count
 * and half of the rest decides.
 */
const QUOTED = /"[^"]*"?|“[^”]*”?|「[^」]*」?/g;

export function isInReadersLanguage(text: string, language: string): boolean {
  if (!/^zh/i.test(language)) return true;
  const own = text.replace(QUOTED, " ");
  const words = own.match(/[A-Za-z]{2,}/g)?.length ?? 0;
  if (words === 0) return true;
  const characters = own.match(/\p{Script=Han}/gu)?.length ?? 0;
  return characters >= words;
}
