// The learner picks a model for a lesson on the classroom page. The portal
// prepares it and names it in the request; the generation has to use that one,
// not the app's default model.
import { NextRequest } from 'next/server';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const getDeepSteamExecution = vi.hoisted(() => vi.fn());
vi.mock('@/lib/server/deepsteam-connection', async (original) => ({
  ...(await original<typeof import('@/lib/server/deepsteam-connection')>()),
  getDeepSteamExecution,
}));

import { contestProviderFromHeaders } from '@/lib/server/contest-provider';
import { resolveModel } from '@/lib/server/resolve-model';

const execution = (model: string) => ({
  provider: {
    base_url: 'http://127.0.0.1:8011/api/contest/internal/model/v1',
    model: `dsexec_${model}`,
    api_key: 'guard',
    provider_type: 'openai',
  },
  connection: { model, provider: 'fixture', provider_label: 'Fixture', text: {}, vision: {} },
  narration: {
    enabled: true,
    mode: 'windows',
    provider: 'windows-system-tts',
    model: 'system-speech',
    voice: 'auto-zh',
  },
  model_snapshot: snapshot(model),
  resolved_model: snapshot(model).resolved_model,
});
const snapshot = (model: string) => ({
  selection: { profile_id: 'p', model_id: model },
  resolved_model: { model, provider: 'fixture' },
});
const request = (headers: Record<string, string>) =>
  new NextRequest('http://127.0.0.1:3793/api/generate-classroom', { method: 'POST', headers });

describe('the model of a lesson', () => {
  beforeEach(() => {
    getDeepSteamExecution.mockReset();
    getDeepSteamExecution.mockImplementation(async (options = {}) =>
      execution(options.modelSnapshot?.resolved_model.model ?? 'default-model'),
    );
  });

  it('is the one the learner chose, and is prepared only once', async () => {
    const { modelConfig, ttsConfig } = await contestProviderFromHeaders(
      request({
        'x-model': 'custom-deepsteam-shared:current',
        'x-deepsteam-model-snapshot': JSON.stringify(snapshot('chosen-model')),
        'x-deepsteam-execution-id': 'dsexec_ready',
      }),
    );
    const resolved = await resolveModel({ ...modelConfig, stage: 'generate-classroom' });
    expect(resolved.modelId).toBe('chosen-model');
    expect(resolved.resolvedModel?.model).toBe('chosen-model');
    expect(getDeepSteamExecution).toHaveBeenCalledExactlyOnceWith({
      modelSnapshot: snapshot('chosen-model'),
      executionId: 'dsexec_ready',
    });
    // Narration is set for the whole app and does not depend on the model.
    expect(ttsConfig?.providerId).toBe('windows-system-tts');
  });

  it("is the app's default when none was named", async () => {
    const { modelConfig } = await contestProviderFromHeaders(
      request({ 'x-model': 'custom-deepsteam-shared:current' }),
    );
    expect((await resolveModel({ ...modelConfig })).modelId).toBe('default-model');
  });

  it('is never replaced silently when the named one cannot be read', async () => {
    await expect(
      contestProviderFromHeaders(
        request({
          'x-model': 'custom-deepsteam-shared:current',
          'x-deepsteam-model-snapshot': '{"selection":null}',
        }),
      ),
    ).rejects.toThrow('Invalid saved model snapshot');
  });
});
