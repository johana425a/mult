/** How many tokens a text has, about. The Host has no tokenizer of the learner's model. */

/** The official meter counts four characters per token. A Chinese character
 * costs more than half a token, so Chinese text needs a correction. */
export function denseTokens(text) {
  const dense = text.match(/[\u2e80-\u9fff\uac00-\ud7af\uf900-\ufaff\uff00-\uffef]/gu)?.length ?? 0;
  return Math.ceil(dense * 0.35);
}

/** The size of a finished request. A picture is left out: its length says nothing about its tokens. */
export function requestTokens({ messages, instructions, input, tools }) {
  const text = JSON.stringify([messages, instructions, input, tools],
    (_key, value) => typeof value === 'string' && value.startsWith('data:') ? '' : value);
  return Math.ceil(text.length / 4) + denseTokens(text);
}
