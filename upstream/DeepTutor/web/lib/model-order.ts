import type { ServiceName } from "@/lib/model-catalog-types";

/** What a name suggests about a model, for providers whose list says nothing about it. */
const NAMED_FOR: Partial<Record<ServiceName, RegExp>> = {
  embedding: /embed|(^|[-/])(bge|gte|e5)-/i,
  stt: /transcri|whisper|(^|[-/])asr(-|$)|speech-to-text/i,
  tts: /(^|[-/])tts(-|$)|text-to-speech/i,
  imagegen: /image|dall-e|flux|stable-diffusion/i,
  videogen: /video|(^|[-/])(sora|veo)(-|$)/i,
};
const OTHER_THAN_CHAT = [...Object.values(NAMED_FOR), /moderation|realtime|audio|rerank|(^|[-/])live(-|$)/i];

const suits = (id: string, service: ServiceName) =>
  service === "llm" || service === "task"
    ? !OTHER_THAN_CHAT.some((kind) => kind.test(id))
    : Boolean(NAMED_FOR[service]?.test(id));

/** "gpt-6.1" before "gpt-6" before "gpt-5.4", and the plain name before its variants. */
function byFamilyThenNewest(left: string, right: string): number {
  const parts = (id: string) => id.toLowerCase().split(/(\d+(?:\.\d+)?)/);
  const a = parts(left);
  const b = parts(right);
  for (let index = 0; index < Math.min(a.length, b.length); index += 1) {
    if (a[index] === b[index]) continue;
    // Every second part is a number.
    return index % 2 ? Number(b[index]) - Number(a[index]) || a[index].localeCompare(b[index]) : a[index].localeCompare(b[index]);
  }
  return a.length - b.length;
}

/**
 * A provider's models with the likely ones for a service first.
 *
 * OpenAI returns some ninety names in no order, chat, voice and picture models
 * together. A name is only a hint, so nothing is left out of the list.
 */
export function orderedModelIds(ids: string[], service: ServiceName): string[] {
  const likely = new Set(ids.filter((id) => suits(id, service)));
  return [...ids].sort(
    (left, right) => Number(likely.has(right)) - Number(likely.has(left)) || byFamilyThenNewest(left, right),
  );
}
