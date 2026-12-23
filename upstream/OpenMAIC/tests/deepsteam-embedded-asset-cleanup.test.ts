import { mkdirSync, mkdtempSync, rmSync, symlinkSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { afterAll, beforeAll, expect, it, vi } from 'vitest';

import { startAssetCollectorSchedule } from '@/lib/persistence/asset-collector-schedule';
import { getServerPersistenceProvider } from '@/lib/persistence/server-provider';

const root = mkdtempSync(join(tmpdir(), 'deepsteam-assets-'));
const database = `pglite:${join(root, 'embedded-postgres')}`;

beforeAll(() => {
  // The installed layout: the embedded database is loaded from runtime/pglite.
  mkdirSync(join(root, 'runtime/pglite'), { recursive: true });
  writeFileSync(join(root, 'runtime/pglite/package.json'), '{}');
  symlinkSync(resolve('node_modules'), join(root, 'runtime/pglite/node_modules'), 'junction');
  vi.stubEnv('DEEPSTEAM_APP_ROOT', root);
  vi.stubEnv('DATABASE_URL', database);
  vi.stubEnv('ASSET_PENDING_TTL_MS', '1');
  vi.stubEnv('ASSET_COLLECTION_GRACE_MS', '0');
});
afterAll(() => {
  vi.unstubAllEnvs();
  rmSync(root, { recursive: true, force: true });
});

it('removes files no lesson uses from the embedded database and keeps the others', async () => {
  const failures = vi.spyOn(console, 'error').mockImplementation(() => {});
  const { pool, assetStore, documentStore } = await getServerPersistenceProvider(database);
  const owner = { key: 'learner' };
  const store = (text: string) =>
    assetStore.put(owner, new Blob([text], { type: 'image/png' }), { contentType: 'image/png' });
  const used = await store('used');
  await store('unused');
  const image = { type: 'image', id: 'e1', src: used, left: 0, top: 0, width: 9, height: 9 };
  await documentStore.saveDocument({
    stage: { id: 's1', name: 'Lesson', createdAt: 1, updatedAt: 1 },
    scenes: [
      {
        id: 'c1',
        stageId: 's1',
        type: 'slide',
        title: 'Slide',
        order: 0,
        content: { type: 'slide', canvas: { id: 'c1', elements: [image] } },
      },
    ],
  } as never);
  await new Promise((done) => setTimeout(done, 20));

  const schedule = startAssetCollectorSchedule()!;
  // A learner's request in the middle of a pass is answered.
  const [, request] = await Promise.all([schedule.collectNow(), pool.query('SELECT 1 AS answer')]);
  await schedule.collectNow();
  await schedule.stop();

  expect(failures).not.toHaveBeenCalled();
  expect(request.rows).toEqual([{ answer: 1 }]);
  // Read after stop(): the pool belongs to the provider and stays open.
  const left = await pool.query('SELECT id FROM asset_entries');
  expect(left.rows).toEqual([{ id: used }]);
  expect((await pool.query('SELECT count(*)::int AS files FROM asset_blobs')).rows).toEqual([
    { files: 1 },
  ]);
  await pool.end();
  // Starting the embedded database alone takes seconds on a busy computer.
}, 30_000);
