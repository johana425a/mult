/**
 * The learner's words are the last thing a model reads before it answers (ADR 0093).
 *
 * The agent loop puts its context (folder, access, output folder) behind the
 * question: a page of English that says nothing about the subject. Small models
 * then answered a question they had not read well, and took "uncompetitive" for
 * "competitive" inhibition. The loop writes the messages of a step in the order
 * it is given, so only the order changes here. The words, the record in the
 * session and the loop's own check for a changed context stay as they are.
 */
const isContext = message => message.source?.kind === 'runtime-context';

export const questionLast = messages => {
  const context = messages.filter(isContext);
  return context.length ? [...context, ...messages.filter(message => !isContext(message))] : messages;
};

export function installQuestionLast(ctx) {
  ctx.on('agent/pre-step', async (_step, next) => {
    const step = await next();
    return step.kind === 'enter' ? { ...step, messages: questionLast(step.messages) } : step;
  });
}
