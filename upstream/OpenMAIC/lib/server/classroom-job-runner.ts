import { createLogger, registerTransientLogSecrets } from '@/lib/logger';
import { redactContestSecrets, type ContestProviderOptions } from '@/lib/server/contest-provider';
import { generateClassroom, type GenerateClassroomInput } from '@/lib/server/classroom-generation';
import { registerClassroomRunner, withClassroomJob } from './classroom-lifecycle';
import { openKeptReplies, stoppedFromOutside } from './kept-replies';
import {
  markClassroomGenerationJobFailed,
  markClassroomGenerationJobRunning,
  markClassroomGenerationJobSucceeded,
  updateClassroomGenerationJobProgress,
  readClassroomGenerationJob,
  assertClassroomGenerationAttempt,
  heartbeatClassroomGenerationJob,
  CLASSROOM_JOB_HEARTBEAT_MS,
} from '@/lib/server/classroom-job-store';

const log = createLogger('ClassroomJob');
const runnerGlobal = globalThis as typeof globalThis & { __deepsteamClassroomRunners?: Map<string, Promise<void>> };
const runningJobs = runnerGlobal.__deepsteamClassroomRunners ??= new Map<string, Promise<void>>();

export function runClassroomGenerationJob(
  jobId: string,
  input: GenerateClassroomInput,
  baseUrl: string,
  providerOptions: ContestProviderOptions = {},
  attemptId?: string,
): Promise<void> {
  const runKey = `${jobId}:${attemptId ?? 'initial'}`;
  const existing = runningJobs.get(runKey);
  if (existing) {
    return existing;
  }

  const controller = new AbortController();
  const jobPromise = (async () => {
    const ownedAttempt = attemptId ?? (await readClassroomGenerationJob(jobId))?.execution?.attemptId;
    if (!ownedAttempt) return;
    return withClassroomJob(jobId, controller.signal, async () => {
    const releaseSecrets = registerTransientLogSecrets([
      providerOptions.modelConfig?.apiKey, providerOptions.ttsConfig?.apiKey, input.webSearchApiKey,
    ]);
    let heartbeat: ReturnType<typeof setInterval> | undefined;
    let heartbeatPending = false;
    const replies = await openKeptReplies(jobId);
    try {
      // Claim queued -> running once before any model request, including when
      // multiple route bundles schedule the same persisted attempt.
      if (!await markClassroomGenerationJobRunning(jobId, ownedAttempt)) return;
      heartbeat = setInterval(() => {
        if (heartbeatPending) return;
        heartbeatPending = true;
        void heartbeatClassroomGenerationJob(jobId, ownedAttempt)
          // A file that cannot be written now is written in ten seconds. Only the
          // loss of this attempt ends it.
          .catch((error) => { if (error?.name === 'AbortError') controller.abort(); else log.warn('No sign of life was written', error); })
          .finally(() => { heartbeatPending = false; });
      }, CLASSROOM_JOB_HEARTBEAT_MS);
      heartbeat.unref?.();

      const result = await generateClassroom(input, {
        baseUrl,
        signal: controller.signal,
        replies,
        ...providerOptions,
        onProgress: async (progress) => {
          await updateClassroomGenerationJobProgress(jobId, progress, ownedAttempt);
        },
      });

      await markClassroomGenerationJobSucceeded(jobId, result, ownedAttempt);
      await replies.forget();
    } catch (error) {
      if (controller.signal.aborted || (error instanceof Error && error.name === 'AbortError')) return;
      const safeMessage = redactContestSecrets(error instanceof Error ? error.message : String(error), providerOptions);
      const message = input.webSearchApiKey ? safeMessage.split(input.webSearchApiKey).join('[REDACTED]') : safeMessage;
      log.error(`Classroom generation job ${jobId} failed:`, message);
      // The same words would only fail once more.
      if (!stoppedFromOutside(error)) await replies.forget();
      try {
        await markClassroomGenerationJobFailed(jobId, message, ownedAttempt);
      } catch (markFailedError) {
        log.error(`Failed to persist failed status for job ${jobId}:`, markFailedError);
      }
    } finally {
      releaseSecrets();
      clearInterval(heartbeat);
    }
    }, () => assertClassroomGenerationAttempt(jobId, ownedAttempt));
  })().catch(error => {
    if (controller.signal.aborted || (error instanceof Error && error.name === 'AbortError')) return;
    throw error;
  });

  runningJobs.set(runKey, jobPromise);
  void jobPromise.finally(() => { if (runningJobs.get(runKey) === jobPromise) runningJobs.delete(runKey); }).catch(() => {});
  registerClassroomRunner(jobId, controller, jobPromise);
  return jobPromise;
}
