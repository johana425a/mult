/** Offline Host contracts. Uses only synthetic task events and the shipped tool definitions. */
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {mkdtemp, realpath, rm} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {dirname, join} from 'node:path';
import {setTimeout as wait} from 'node:timers/promises';
import {installSurfaceTools} from '../runtime/harness/surface_tools.mjs';
import {createExecutionTasks} from '../runtime/harness/execution_tasks.mjs';

async function fixture(invoke) {
  const tools = new Map(), hooks = new Map();
  const ctx = {tools:{register:tool=>tools.set(tool.name,tool)}, on:(name,fn)=>hooks.set(name,fn),
    effect:fn=>fn()};
  let task = {owner:'fixture', native_workspace_id:'ws', task_id:'root-run', interaction:{
    binding_identity:{mastery_path:'A'}, context_ref:'A-ref', surface:'learning',
    tools:[{name:'mastery_switch'}, {name:'mastery_leave'}, {name:'read_source'}]}};
  const api = await installSurfaceTools(ctx, {rootId:id=>id==='child'?'parent':id,
    context:id=>id==='unrelated'?undefined:task, operationId:exec=>exec.callId, invoke});
  const exec = (id, name, args) => ({agent:{id},callId:'1',name,arguments:args});
  async function call(id, name, args) {
    const current = exec(id,name,args);
    const reason = api.closedReason(current);
    if (reason) throw Error(reason);
    return tools.get(name).execute(args, current);
  }
  return {api,call, step:id=>hooks.get('agent/pre-step')({agent:{id}},()=>({kind:'continue'})),
    fresh:()=>{task = {...task, task_id:'new-run'}}};
}

for (const change of ['mastery_switch', 'mastery_leave']) {
  test(change + ' blocks the remainder of the batch and stale child operations', async () => {
    let finish, count=0;
    const f = await fixture(() => {count++; return new Promise(resolve=>{finish=resolve})});
    const request = {name:change, arguments:change==='mastery_switch'?{path_id:'B'}:{}};
    await assert.rejects(f.call('child','invoke_surface_tool',request), /main tutor/);
    const changeCall = f.call('parent','invoke_surface_tool',request);
    await assert.rejects(f.call('child','learning_records',{action:'save_summary'}), /in progress/);
    finish({terminate:true, mastery_changed:true, content:'changed'});
    await changeCall;
    assert.equal(count,1);
    for (const id of ['parent','child']) {
      assert.equal((await f.step(id)).kind,'reject');
      for (const name of ['invoke_surface_tool','read_surface_context','learning_records','exec','write']) {
        await assert.rejects(f.call(id,name,{}), /course changed/);
      }
    }
    assert.equal((await f.step('unrelated')).kind,'continue');
    f.fresh();
    assert.equal((await f.step('child')).kind,'continue');
  });
}

test('a refused path change leaves old tools available and records scoped', async () => {
  const seen=[];
  const f = await fixture(async body=>{seen.push(body);return {terminate:false,content:'unchanged'}});
  await f.call('parent','invoke_surface_tool',{name:'mastery_switch',arguments:{path_id:'missing'}});
  assert.equal((await f.step('parent')).kind,'continue');
  await f.call('child','learning_records',{action:'save_summary',content:'ok'});
  assert.equal(seen[1].teaching_ref,'A-ref');
});

test('append only on matching topics, including branches, continuation and task reuse', async t => {
  const parent = await realpath(tmpdir());
  const profile = await mkdtemp(join(parent,'ds-mastery-tasks-'));
  const journals = new Map();
  const workspaces = {
    async createSession() {
      const id = 's' + journals.size;
      journals.set(id,[]);
      return {session:{id}};
    },
    async events(id) {
      const events = journals.get(id);
      return {events,session:{status:'idle'},next_seq:events.length};
    },
    async turn(id) {
      const events = journals.get(id);
      const run_id = 'run' + events.length;
      events.push({type:'turn/end',outcome:'completed',seq:events.length+1,run_id});
      return {run_id};
    },
    async cancel() {}
  };
  let api;
  t.after(async()=>{
    await api?.close();
    const created = await realpath(profile);
    assert.equal(created,profile);
    assert.equal(dirname(created),parent);
    await rm(created,{recursive:true,force:true});
  });
  api = await createExecutionTasks({profile,workspaces,pollMs:1});
  const input = (turn,path,prev) => ({
    owner:'fixture',task_key:turn,source:'learning',workspace_id:'ws',native_workspace_id:'ws',
    surface:'learning',conversation_id:'lesson',text:'continue',
    interaction:{binding_identity:{mastery_path:path},native_branch:{turn,path:turn,parent_turn:prev,parent_path:prev}}
  });
  async function run(body) {
    const {task} = await api.create(body);
    for (let attempt=0;attempt<100;attempt++) {
      const {tasks} = await api.list('fixture');
      const current = tasks.find(item=>item.id===task.id);
      if (current.status==='completed') return current;
      assert.notEqual(current.status,'failed');
      await wait(10);
    }
    assert.fail('Synthetic run did not settle');
  }
  const a = await run(input('first','A'));
  const a2 = await run(input('second','A','first'));
  assert.equal(a2.session_id,a.session_id);
  const b = await run(input('third','B','second'));
  assert.notEqual(a2.session_id,b.session_id);
  await assert.rejects(api.create(input('third','A','second')), /execution_source_context_changed/);
  await assert.rejects(api.create({...input('fourth','B','third'),continuation_task_id:a.id}),
    /execution_source_context_changed/);
});
