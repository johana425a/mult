/** Offline regression tests for repeated provider call IDs. */
import assert from 'node:assert/strict';
import { mkdtemp, mkdir, readFile, readdir, realpath, rm, writeFile } from 'node:fs/promises';
import { registerHooks } from 'node:module';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { test } from 'node:test';
import { setTimeout as delay } from 'node:timers/promises';

const root = dirname(import.meta.dirname);
const source = new URL('../integration/harness/', import.meta.url).href;
const runtime = new URL('../runtime/harness/', import.meta.url).href;
registerHooks({
  resolve(id, context, next) {
    if (context.parentURL?.startsWith(source) && !id.startsWith('.') && !id.startsWith('node:')) {
      return next(id, { ...context, parentURL: context.parentURL.replace(source, runtime) });
    }
    return next(id, context);
  },
});

function scriptedReply(block) {
  const events = [
    {type:'message_start',message:{usage:{input_tokens:10}}},
    {type:'content_block_start',index:0,content_block:block},
    {type:'content_block_stop',index:0},
    {type:'message_delta',delta:{stop_reason:block.type === 'tool_use' ? 'tool_use' : 'end_turn'},usage:{output_tokens:3}},
    {type:'message_stop'},
  ];
  return new Response(events.map(e => 'event: ' + e.type + '\ndata: ' + JSON.stringify(e) + '\n\n').join(''),
    {headers:{'content-type':'text/event-stream'}});
}

test('the pinned loop preserves each delivery and tool name when the model reuses a call ID', async t => {
  const parent = await realpath(tmpdir());
  const dir = await mkdtemp(join(parent, 'deepsteam-followup-deliveries-'));
  const profile = join(dir,'profile'), folder = join(dir,'workspace');
  let host;
  const previousHome = process.env.DSH_HOME;
  t.after(async () => {
    await host?.ctx.fiber.dispose();
    if (previousHome === undefined) delete process.env.DSH_HOME; else process.env.DSH_HOME = previousHome;
    const actual = await realpath(dir);
    assert.equal(actual,dir);
    assert.equal(dirname(actual),parent);
    assert.ok(actual.startsWith(join(parent,'deepsteam-followup-deliveries-')));
    await rm(actual, { recursive:true, force:true });
  });
  await mkdir(profile);
  await mkdir(folder);
  process.env.DSH_HOME = profile;
  const first = join(folder,'first.txt'), second = join(folder,'second.txt');
  await writeFile(first, 'original');
  await writeFile(second, 'second');
  const present = path => ({type:'tool_use',id:'call_0',name:'present',input:{files:[{path}]}});
  const done = {type:'text',text:'done'};
  const write = {file_path:join(folder,'denied.txt'),content:'decline this fixture operation'};
  const replies = [present(first), present(second), {type:'tool_use',id:'call_0',name:'write',input:write}, done, present(first),
    {type:'tool_use',id:'call_0',name:'job_list',input:{}}, done];
  t.mock.method(globalThis,'fetch',async url => {
    assert.match(String(url), /\/messages$/);
    assert.ok(replies.length,'Unexpected provider request');
    return scriptedReply(replies.shift());
  });
  const { createHost } = await import('../integration/harness/host.mjs');
  const { requestCredential } = await import('../integration/harness/credentials.mjs');
  const callbacks = [];
  const open = permissionMode => createHost({
    profile, sessions:join(profile,'sessions'), port:0, permissionMode,
    python:join(root,'runtime','python','python.exe'),
    credentialHelper:join(root,'integration','harness','credential_store.py'),
    async invokeSurfaceTool(body) {
      callbacks.push(body);
      return {content:'accepted'};
    },
    async resolveWorkspaceRoute() {
      return {provider:'deepseek-official',model:'deepseek-flash',route_id:'dsroute_fixture',
        resolved_model:{model:'deepseek-flash'},runWithCredentials:fn => requestCredential.run({apiKey:'fixture'},fn)};
    },
  });
  host = await open('exact-action-once');
  const {workspace} = await host.workspaces.register({path:folder});
  const {session} = await host.workspaces.createSession({workspace_id:workspace.id});
  async function send(text, task_context) {
    const {run_id} = await host.workspaces.turn(session.id, {text,task_context});
    for (let i=0; i<500; i++) {
      const snapshot = await host.workspaces.events(session.id);
      for (const card of snapshot.pending_approvals) {
        assert.deepEqual(card.exact_action.arguments, write);
        await host.workspaces.approve({session_id:session.id,approval_id:card.id,decision:'deny'});
      }
      if (snapshot.session.status === 'idle') {
        assert.equal(snapshot.events.findLast(e => e.type === 'turn/end')?.outcome,'completed');
        return snapshot.events.filter(e => e.run_id === run_id && e.type === 'tool/result');
      }
      await delay(20);
    }
    assert.fail('Fixture timed out');
  }
  await send('Present both files.');
  await writeFile(first,'revised');
  await send('Present the revision and list tools.');
  assert.equal(replies.length,0);
  async function verify() {
    const {events} = await host.workspaces.events(session.id);
    const deliveries = events.filter(e => e.type === 'deliverables/presented');
    assert.deepEqual(deliveries.map(e => e.files[0].filename), ['first.txt','second.txt','first.txt']);
    const content = await Promise.all(deliveries.map(async e =>
      (await host.workspaces.deliveredFile(session.id,e.seq,0)).binary.toString()));
    assert.deepEqual(content,['original','second','revised']);
    const calls = events.filter(e => e.type === 'tool/call');
    const results = events.filter(e => e.type === 'tool/result');
    assert.deepEqual(results.map(e => e.tool_name),['present','present','write','present','job_list']);
    assert.deepEqual(results.map(e => e.call_seq),calls.map(e => e.seq));
    assert.deepEqual(events.find(e => e.type === 'approval/asked').approval.exact_action.arguments,write);
  }
  await verify();
  await host.ctx.fiber.dispose();
  host = undefined;
  host = await open();
  await verify();

  await t.test('a legacy ID can recover only its first matching presentation',async () => {
    await host.ctx.fiber.dispose();
    host = undefined;
    const path = join(profile,'delivery-snapshots','catalog.json');
    const catalog = JSON.parse(await readFile(path,'utf8'));
    assert.equal(Object.keys(catalog).length,3);
    const original = Object.values(catalog).find(files => files[0].size_bytes === Buffer.byteLength('original'));
    assert.ok(original);
    await writeFile(path,JSON.stringify({[session.id + ':call_0']:original}));
    host = await open();
    const {events} = await host.workspaces.events(session.id);
    const [firstEvent,otherFile,revision] = events.filter(e => e.type === 'deliverables/presented');
    assert.equal((await host.workspaces.deliveredFile(session.id,firstEvent.seq,0)).binary.toString(),'original');
    for (const event of [otherFile,revision]) {
      assert.equal(event.files[0].sha256,undefined);
      await assert.rejects(host.workspaces.deliveredFile(session.id,event.seq,0),{code:'DELIVERABLE_SNAPSHOT_MISSING'});
    }
  });

  await t.test('distinct operations under one provider ID remain idempotent after restart',async () => {
    const task = {owner:'fixture',task_id:'task-one',native_workspace_id:'native',source:'chat',
      conversation_id:'conversation',interaction:{surface:'chat',output_dir:folder,context_ref:'fixture',
        tools:[{name:'take_note',parameters:{type:'object',properties:{content:{type:'string'}}}}]}};
    const op = (name,input) => ({type:'tool_use',id:'call_0',name,input});
    const note = content => op('invoke_surface_tool',{name:'take_note',arguments:{content}});
    const save = content => op('learning_records',{action:'save_summary',content});
    const run = async () => {
      replies.push(note('one'),note('two'),note('one'),save('three'),save('four'),done);
      const results = await send('Exercise the fixture tools.',structuredClone(task));
      assert.equal(replies.length,0);
      assert.deepEqual(results.map(e => e.call_id),Array(5).fill('call_0'));
      return results;
    };
    const initial = await run();
    assert.deepEqual(callbacks.map(c => c.arguments.content),['one','two','three','four'],JSON.stringify(initial.map(e => e.text)));
    assert.ok(initial.every(e => !e.is_error));
    assert.equal(callbacks[0].call_id,'call_0');
    assert.equal(new Set(callbacks.map(c => c.call_id)).size,4);
    for (const body of callbacks.slice(2)) assert.equal(body.operation.call_id,body.call_id);
    await host.ctx.fiber.dispose();
    host = undefined;
    host = await open();
    assert.ok((await run()).every(e => !e.is_error));
    assert.equal(callbacks.length,4);

    const path = join(profile,'operation-receipts');
    const names = await readdir(path);
    assert.equal(names.length,4);
    async function markUncertain(callId) {
      for (const filename of names) {
        const fullPath = join(path,filename);
        const receipt = JSON.parse(await readFile(fullPath,'utf8'));
        if (receipt.identity.at(-1) === callId) {
          receipt.status = 'started';
          delete receipt.result;
          await writeFile(fullPath,JSON.stringify(receipt));
          return;
        }
      }
      assert.fail('Expected an existing operation receipt');
    }
    await markUncertain(callbacks.at(-1).call_id);
    const retried = await run();
    assert.ok(retried.at(-1).is_error);
    assert.match(retried.at(-1).text,/may have changed files|OPERATION_OUTCOME_UNCERTAIN/);
    assert.equal(callbacks.length,4);
    await markUncertain('call_0');
    replies.push(note('one'),note('different after interruption'),done);
    const interrupted = await send('Check the first operation.',structuredClone(task));
    assert.deepEqual(interrupted.map(e => e.is_error),[true,true]);
    assert.match(interrupted[0].text,/may have changed files|OPERATION_OUTCOME_UNCERTAIN/);
    assert.equal(callbacks.length,4);
  });
});
