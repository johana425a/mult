// DeepSteam: deleting a lesson removes everything that was written for it, whether it is finished, failed or still
// being made, and nothing that arrives late is written afterwards. The October update of the classroom had dropped these
// calls without any test noticing, so the last test here reads the sources.
import { promises as fs, mkdtempSync, readFileSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { afterAll, beforeAll, describe, expect, it } from 'vitest';
import type { Scene, Stage } from '../lib/types/stage';

const root = mkdtempSync(path.join(os.tmpdir(), 'lesson-deletion-'));
const classrooms = path.join(root, 'shown', 'classrooms');
const failures = path.join(root, 'shown', 'generation-failures');
const jobs = path.join(root, 'jobs-data', 'classroom-jobs');
const settings = { OPENMAIC_DATA_DIR: path.join(root, 'jobs-data'), OPENMAIC_CLASSROOMS_DIR: classrooms, IMAGE_SEEDREAM_API_KEY: 'made-up' };
const before = Object.keys(settings).map(name => [name, process.env[name]] as const);

let lifecycle: typeof import('../lib/server/classroom-lifecycle');
let storage: typeof import('../lib/server/classroom-storage');
let bytes: typeof import('../lib/server/classroom-media-bytes');
let media: typeof import('../lib/server/classroom-media-generation');
let narrated: typeof import('../lib/server/full-narrated-export');

beforeAll(async () => {
  // The desktop program keeps the lessons and the jobs in two places, as here.
  Object.assign(process.env, settings);
  lifecycle = await import('../lib/server/classroom-lifecycle');
  storage = await import('../lib/server/classroom-storage');
  bytes = await import('../lib/server/classroom-media-bytes');
  media = await import('../lib/server/classroom-media-generation');
  narrated = await import('../lib/server/full-narrated-export');
});
afterAll(async () => {
  for (const [name, value] of before) if (value === undefined) delete process.env[name]; else process.env[name] = value;
  await fs.rm(root, { recursive: true, force: true });
});

const stage = (id: string) => ({ id, name: 'Haemoglobin', createdAt: 0, updatedAt: 0 }) as unknown as Stage;
const names = (directory: string) => fs.readdir(directory).catch(() => [] as string[]);
const picture = (stageId: string) => bytes.persistClassroomMediaBytes({ stageId, bytes: Buffer.from('picture'), mime: 'image/png' });

/** What a lesson leaves on the disk while it is made: its place, a picture, a page that failed. */
async function begin(stageId: string) {
  await storage.reserveClassroom(stageId, stage(stageId));
  await picture(stageId);
  await storage.writeJsonFileAtomic(path.join(failures, stageId, 'page-1.json'), { private: true });
}

describe('deleting a lesson', () => {
  it('removes what a failed lesson had written, although it never got a result', async () => {
    await lifecycle.withClassroomJob('job_failed', new AbortController().signal, async () => {
      await begin('first_try');
      await begin('second_try');
    });
    expect(JSON.parse(readFileSync(path.join(jobs, 'job_failed.resources.json'), 'utf8')).stages).toEqual(['first_try', 'second_try']);
    await lifecycle.deleteClassroomGenerationJob('job_failed');
    expect(await names(classrooms)).toEqual([]);
    expect(await names(failures)).toEqual([]);
    expect(await names(jobs)).toEqual([]);
  });

  it('stops a lesson that is still being made and lets none of its late results in', async () => {
    const controller = new AbortController();
    let late: Promise<unknown> = Promise.resolve();
    const made = lifecycle.withClassroomJob('job_running', controller.signal, async () => {
      await begin('unfinished');
      await new Promise<void>(resolve => controller.signal.addEventListener('abort', () => resolve(), { once: true }));
      late = Promise.allSettled([picture('unfinished'), storage.persistClassroom({ id: 'unfinished', stage: stage('unfinished'), scenes: [] }, '')]);
      await late;
    });
    lifecycle.registerClassroomRunner('job_running', controller, made);
    await expect.poll(() => names(failures)).toEqual(['unfinished']);
    await lifecycle.deleteClassroomGenerationJob('job_running');
    expect(await late).toMatchObject([{ status: 'rejected', reason: { name: 'AbortError' } }, { status: 'rejected', reason: { name: 'AbortError' } }]);
    expect(await names(classrooms)).toEqual([]);
    expect(await names(failures)).toEqual([]);
  });

  it('refuses a picture that is finished after its lesson was deleted, and only that one', async () => {
    await storage.persistClassroom({ id: 'gone', stage: stage('gone'), scenes: [] }, '');
    await storage.persistClassroom({ id: 'kept', stage: stage('kept'), scenes: [] }, '');
    await lifecycle.deleteOwnedClassroom('gone');
    await expect(picture('gone')).rejects.toMatchObject({ name: 'AbortError' });
    await expect(picture('kept')).resolves.toContain('/api/classroom-media/kept/media/');
    expect((await names(classrooms)).sort()).toEqual(['kept', 'kept.json']);
    await lifecycle.deleteOwnedClassroom('kept');
  });

  it('never takes a lesson that belongs to somebody else for its own', async () => {
    await storage.persistClassroom({ id: 'older', stage: stage('older'), scenes: [] }, '');
    await lifecycle.withClassroomJob('job_collided', new AbortController().signal, async () => {
      await expect(storage.reserveClassroom('older', stage('older'))).rejects.toMatchObject({ code: 'EEXIST' });
      await begin('mine');
    });
    await lifecycle.deleteClassroomGenerationJob('job_collided');
    expect(await names(classrooms)).toEqual(['older.json']);
    await lifecycle.deleteOwnedClassroom('older');
  });

  it('ends the speech of an export when its lesson is deleted meanwhile', async () => {
    const scenes = [{ id: 's1', stageId: 'spoken', type: 'slide', title: 'One', order: 0, content: { type: 'slide' },
      actions: [{ id: 'a1', type: 'speech', text: 'Haemoglobin has four chains.' }] }] as unknown as Scene[];
    await storage.persistClassroom({ id: 'spoken', stage: stage('spoken'), scenes }, '');
    let asked = false;
    const exported = narrated.prepareFullNarratedExport({ courseId: 'spoken', scenes }, {
      readCourse: storage.readClassroom, readCache: async () => null, writeCache: async () => {}, loadAudio: async () => null,
      synthesize: ({ signal }: { signal?: AbortSignal }) => new Promise((_, reject) => {
        asked = true;
        signal?.addEventListener('abort', () => reject(new DOMException('stopped', 'AbortError')), { once: true });
      }),
      saveAudio: async () => { throw new Error('nothing may be saved'); },
    } as unknown as Parameters<typeof narrated.prepareFullNarratedExport>[1]);
    const ended = expect(exported).rejects.toBeTruthy();
    await expect.poll(() => asked).toBe(true);
    await lifecycle.deleteOwnedClassroom('spoken');
    await ended;
    expect(await names(classrooms)).toEqual([]);
  });

  it('asks for no further picture once the lesson was stopped', async () => {
    const stopped = AbortSignal.abort();
    const outline = { id: 'o', type: 'slide', title: 'One', description: '', keyPoints: [], order: 1,
      mediaGenerations: [{ type: 'image', elementId: 'gen_img_1', prompt: 'a chain' }] };
    await expect(media.generateMediaForClassroom([outline] as never, 'pictures', '', stopped)).rejects.toMatchObject({ name: 'AbortError' });
    await lifecycle.deleteOwnedClassroom('pictures');
  });
});

describe('the sources', () => {
  it('write below a lesson only through the check for a deleted lesson', () => {
    const writes = /\bfs\.(?:mkdir|writeFile|rename|copyFile|appendFile)\(|\bwriteJsonFile(?:Atomic|Exclusive)\(|\bensureDir\(/;
    for (const name of ['classroom-generation', 'classroom-media-bytes', 'classroom-media-generation', 'full-narrated-export']) {
      const source = readFileSync(path.join(__dirname, '..', 'lib', 'server', `${name}.ts`), 'utf8');
      const open = source.split('\n').filter(line => writes.test(line) && !/withClassroomWrite\(/.test(line));
      // The one helper that the wrapped calls share.
      expect(open.filter(line => !/^async function ensureDir\(|^ {2}await fs\.mkdir\(dir, /.test(line)), name).toEqual([]);
    }
  });
});
