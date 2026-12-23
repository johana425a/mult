/** Offline workspace migration integration. Exercise the real registry and
 * session headers. No native driver, listener, command or provider is allowed. */
import assert from 'node:assert/strict';
import { registerHooks, syncBuiltinESMExports } from 'node:module';
import { join, dirname, basename } from 'node:path';
import { pathToFileURL, fileURLToPath } from 'node:url';
import { tmpdir } from 'node:os';
import { mkdtemp, mkdir, realpath, rm, readdir } from 'node:fs/promises';
import { readFileSync } from 'node:fs';
import cp from 'node:child_process';
import net from 'node:net';
import { test } from 'node:test';
import { setTimeout as delay } from 'node:timers/promises';

const root = dirname(import.meta.dirname);
const mode = process.argv.includes('--runtime') ? 'runtime' : 'integration';
const base = pathToFileURL(join(root, mode, 'harness') + '/').href;
const deps = pathToFileURL(join(root, 'runtime', 'harness') + '/').href;
const disallow = () => { throw new Error('Forbidden external action in workspace fixture'); };
globalThis.fetch = disallow;
for (const key of ['spawn','spawnSync','exec','execSync','execFile','execFileSync','fork']) cp[key] = disallow;
net.Server.prototype.listen = net.Socket.prototype.connect = disallow;
syncBuiltinESMExports();
registerHooks({
  resolve(id, ctx, next) {
    if (id.includes('@trycua') || (id.endsWith('.node') && id.includes('cua'))) disallow();
    if (ctx.parentURL?.startsWith(base) && !id.startsWith('.') && !id.startsWith('node:') && !id.startsWith('file:'))
      return next(id, {...ctx, parentURL:ctx.parentURL.replace(base, deps)});
    return next(id, ctx);
  },
  load(url, ctx, next) {
    if (!url.startsWith(base) || !url.endsWith('.mjs') || url.includes('node_modules/')) return next(url, ctx);
    const path = fileURLToPath(url), name = basename(path);
    let src = readFileSync(path, 'utf8');
    if (name === 'host.mjs') src = src.replace(/^  await ctx\.plugin\((WebServer|AccountPlatform|AccountLlm),.*$/gm, '');
    if (name === 'workspaces.mjs') src = src.replace('installExtensionTools(ctx,{profile:',
      "installExtensionTools(ctx,{extensionsRoot:join(options.profile,'extensions'),profile:");
    if (name === 'capabilities.mjs') src = src
      .replaceAll("join(import.meta.dirname, '../../extensions/skills')", "join(options.profile, 'empty-skills')")
      .replaceAll("join(import.meta.dirname, '../../runtime/deeptutor-packages/deeptutor/skills/builtin')",
        "join(options.profile, 'empty-bundled')");
    return {format:'module', source:src, shortCircuit:true};
  },
});

test(mode + ': migrated locations retain history but cannot become writable on restart', async t => {
  const parent = await realpath(tmpdir());
  const tmp = await mkdtemp(join(parent, 'ds-ws-test-'));
  const profile = join(tmp, 'profile'), old = join(tmp, 'before'), current = join(tmp, 'after');
  let host;
  t.after(async () => {
    await host?.ctx.fiber.dispose();
    const target = await realpath(tmp);
    assert.equal(target, tmp);
    assert.equal(dirname(target), parent);
    assert.match(basename(target), /^ds-ws-test-[A-Za-z0-9_-]+$/);
    console.log('Removing isolated fixture', target);
    await rm(target, {recursive:true, force:true});
  });
  process.env.DSH_HOME = profile;
  process.env.USERPROFILE = process.env.HOME = tmp;
  await Promise.all([profile, old, current].map(path=>mkdir(path)));
  const { createHost } = await import(base + 'host.mjs');
  let moved = false;
  const open = () => createHost({
    profile, sessions:join(profile, 'sessions'), python:'offline-only', resolveWorkspaceRoute:disallow,
    async resolveWorkspaceMetadata(path) {
      if (path === old && moved) return {path, status:'migrated', archived:true, read_only:true,
        migrated_workspace_id:'native-x', migrated_to:current, name:'Project X', kind:'workspace'};
      if (path === (moved ? current : old)) return {path, workspace_id:'native-x', status:'ready',
        archived:false, name:'Project X', kind:'workspace'};
      return null;
    }
  });
  host = await open();
  const { workspace } = await host.workspaces.register({path:old});
  const { session } = await host.workspaces.createSession({workspace_id:workspace.id});
  moved = true;
  const migrated = {code:'workspace_migrated', status:409};
  await assert.rejects(host.workspaces.turn(session.id, {text:'never execute'}), migrated);
  await host.ctx.fiber.dispose();
  host = await open();
  const ws = host.workspaces;
  const oldRow = (await ws.list()).workspaces.find(item=>item.id === workspace.id);
  assert.equal(oldRow.migrated_to, current);
  assert.equal(oldRow.status, 'migrated');
  assert.equal(oldRow.archived, true);
  assert.equal(oldRow.read_only, true);
  assert.equal(oldRow.native_workspace_id, null);
  assert.deepEqual(oldRow.session_ids, [session.id]);
  assert.equal((await ws.listSessions(workspace.id)).sessions[0].id, session.id);
  assert.equal((await ws.events(session.id)).session.cwd, old);
  await assert.rejects(ws.turn(session.id, {text:'never execute'}), migrated);
  await assert.rejects(host.interactions.plan(session.id,true),migrated);
  await assert.rejects(host.interactions.answer(session.id,'old-card',{cancel:true}),migrated);
  await assert.rejects(ws.createSession({workspace_id:workspace.id}), migrated);
  await assert.rejects(ws.register({path:old}), migrated);
  await assert.rejects(ws.documents(workspace.id,'list',{}), migrated);
  await assert.rejects(ws.manage(workspace.id, {phase:'prepare', archived:false}), migrated);
  const target = (await ws.register({path:current})).workspace;
  assert.notEqual(target.id, workspace.id);
  assert.equal(target.native_workspace_id, 'native-x');
  assert.equal((await ws.register({path:current})).workspace.id, target.id);
  assert.equal((await ws.createSession({workspace_id:target.id})).session.cwd, current);
  assert.deepEqual((await ws.list()).workspaces.filter(row=>!row.archived).map(row=>row.path), [current]);
  assert.deepEqual(await readdir(old), []);
});

test(mode + ': workspace-only terminal decisions are per execution and never run a process', async t => {
  const parent = await realpath(tmpdir());
  const tmp = await mkdtemp(join(parent, 'ds-terminal-test-'));
  const profile = join(tmp, 'profile'), folder = join(tmp, 'course');
  let host;
  t.after(async () => {
    await host?.ctx.fiber.dispose();
    globalThis.fetch = disallow;
    const target = await realpath(tmp);
    assert.equal(target, tmp);
    assert.equal(dirname(target), parent);
    assert.match(basename(target), /^ds-terminal-test-[A-Za-z0-9_-]+$/);
    console.log('Removing isolated fixture', target);
    await rm(target, {recursive:true, force:true});
  });
  process.env.DSH_HOME = profile;
  process.env.USERPROFILE = process.env.HOME = tmp;
  await mkdir(profile); await mkdir(folder);
  const {createHost} = await import(base + 'host.mjs');
  const {requestCredential} = await import(base + 'credentials.mjs');
  const scripted = [], dispatched = [];
  globalThis.fetch = async url => {
    assert.match(String(url), /\/messages$/);
    const blocks = [scripted.shift()].flat();
    assert.ok(blocks[0], 'Unexpected model request');
    const frames = [
      {type:'message_start', message:{usage:{input_tokens:10}}},
      ...blocks.flatMap((block, index)=>[{type:'content_block_start', index, content_block:block},
        {type:'content_block_stop', index}]),
      {type:'message_delta', delta:{stop_reason:blocks[0].type==='tool_use'?'tool_use':'end_turn'}, usage:{output_tokens:3}},
      {type:'message_stop'}
    ];
    return new Response(frames.map(f=>'event: '+f.type+'\ndata: '+JSON.stringify(f)+'\n\n').join(''),
      {headers:{'content-type':'text/event-stream'}});
  };
  const open = async permissionMode => {
    host = await createHost({profile, sessions:join(profile,'sessions'), python:'fixture-only', permissionMode,
      async resolveWorkspaceRoute(){return {provider:'deepseek-official',model:'deepseek-flash',route_id:'fixture',
        resolved_model:{model:'deepseek-flash'},runWithCredentials:fn=>requestCredential.run({apiKey:'fake'},fn)};}});
    // Registered after the production checks. Never invoke the tool body.
    host.ctx.on('tools/execute', async (exec, next) => {
      if (!['exec','pwsh'].includes(exec.name)) return next();
      dispatched.push(exec.name);
      throw new Error('Synthetic terminal body intercepted.');
    });
    return (await host.workspaces.register({path:folder})).workspace;
  };
  let workspace = await open();
  let serial = 0;
  const probe = async (tools, choices, opts={}) => {
    const {workspaces:ws, interactions} = host;
    const id = (await ws.createSession({workspace_id:workspace.id})).session.id;
    const before = dispatched.length;
    const command = opts.command ?? 'fixture-only verb';
    const questions = [];
    const task = {owner:'fixture', task_id:'case_'+(++serial), surface:'chat', conversation_id:id,
      source:'chat', interaction:{surface:'chat', tools:[], context_ref:'test', history:'[]',
        disabled_tools:opts.disabled ?? [], output_dir:join(folder,'outputs')}};
    if (opts.child) task.parent_task_id = 'parent-fixture';
    if (opts.plan) await interactions.plan(id, true);
    // An inner list stands for the calls of one reply.
    const call = (name, slot=0)=>({type:'tool_use', id:'reused-'+name+(slot||''), name,
      input:name==='pwsh'?{command,description:'Inert fixture'}:{code:command,language:'python'}});
    scripted.push(...tools.map(item=>Array.isArray(item) ? item.map(call) : call(item)), {type:'text', text:'finished'});
    await ws.turn(id, {text:opts.zh?'模拟':'test', access_level:opts.access ?? 'workspace',
      ...(opts.standalone ? {} : {task_context:task})});
    for (let i=0; i<450; i++) {
      const snap = await ws.events(id);
      assert.equal(snap.pending_approvals.length, 0, 'A second approval channel was used');
      const state = await interactions.state(id, {panel_poll:true});
      for (const item of state.pending_questions) {
        const q = item.questions[0];
        assert.equal(q.id, 'terminal_permission');
        assert.deepEqual(q.options.map(x=>x.label), opts.zh ? ['不允许','仅允许这次'] : ['Deny','Allow once']);
        assert.ok(q.detail.includes(folder) && q.detail.includes(command));
        assert.ok(q.detail.length <= 8000);
        const choice = choices[questions.length];
        assert.ok(choice, 'Unexpected prompt '+JSON.stringify(opts));
        questions.push(q);
        if (choice === 'stop') {
          await ws.cancel(id);
          scripted.length = 0;
          await assert.rejects(interactions.answer(id, item.id, {answers:[{id:q.id,selected:[q.options[1].label]}]}));
          break;
        }
        if (choice === 'plan') await interactions.plan(id, true);
        const decision = choice === 'custom' ? {selected:[], custom:q.options[1].label}
          : {selected:[q.options[choice === 'deny' ? 0 : 1].label]};
        assert.equal(item.host_permission, true);
        await interactions.answer(id, item.id, choice === 'cancel' ? {cancel:true} : {answers:[{id:q.id, ...decision}], nonce:item.answer_nonce});
      }
      if (snap.session.status === 'idle') {
        assert.equal(scripted.length, 0, JSON.stringify(snap.events.slice(-2)).slice(-500));
        assert.equal(questions.length, choices.length, JSON.stringify(snap.events.slice(-4)).slice(-700));
        assert.deepEqual(dispatched.slice(before), opts.allowed ?? [], JSON.stringify(snap.events.filter(e=>e.type==='tool/result')).slice(-850));
        return snap.events.filter(e=>e.type === 'tool/result');
      }
      await delay(10);
    }
    throw new Error('Timed out waiting for synthetic terminal decision');
  };
  await probe(['pwsh','pwsh'], ['allow','deny'], {allowed:['pwsh'],standalone:true});
  await probe(['exec','exec'], ['deny','allow'], {allowed:['exec'],zh:true});
  for (const choice of ['custom','cancel','stop','plan']) await probe(['pwsh'], [choice]);
  await probe(['exec'], [], {disabled:['ask_user_question']});
  await probe(['pwsh'], [], {child:true});
  await probe(['exec'], [], {plan:true});
  // Listing files needs no command (ADR 0088): the model is told so once, and
  // only a listing it asks for after that is put before the user.
  const listing = {command:'Get-ChildItem -Recurse -File | Select-Object FullName'};
  const [told] = await probe(['pwsh'], [], listing);
  assert.match(told.text, /Not run.*glob or catalog_workspace/);
  const twice = await probe([['pwsh','exec'],'exec'], ['allow'], {...listing, allowed:['exec']});
  assert.equal(twice.filter(e=>/Not run/.test(e.text)).length, 2);
  const long = await probe(['exec'], [], {command:'a'.repeat(8100)});
  assert.match(long[0].text, /too long for complete review/);
  await probe(['pwsh'], ['deny'], {access:'full'});
  await host.workspaces.setAccess({default_access:'full'});
  await probe(['pwsh','exec'], [], {access:'full', allowed:['pwsh','exec']});
  await probe(['pwsh'], [], {...listing, access:'full', allowed:['pwsh']});
  await host.ctx.fiber.dispose();
  workspace = await open('exact-action-once');
  await probe(['pwsh'], ['allow'], {allowed:['pwsh'], standalone:true});
});
