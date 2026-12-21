/** Synthetic admission, child and recovery tests. No model, shell or service. */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { existsSync } from 'node:fs';
import { mkdtemp, realpath, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { basename, dirname, join } from 'node:path';
import { setTimeout as sleep } from 'node:timers/promises';

const requireRuntime = process.argv.includes('--runtime') || process.env.DEEPSTEAM_TEST_RUNTIME === '1';
for(const location of ['integration','runtime']) test(location+' 受付と再開時にタスクの権限を拡大しない',async t=>{
  if (location === 'runtime' && !requireRuntime && !existsSync(new URL('../runtime/', import.meta.url))) {
    return t.skip('ソース配布版には実行環境が含まれていません。');
  }
  const {createExecutionTasks}=await import('../'+location+'/harness/execution_tasks.mjs');
  const parent=await realpath(tmpdir());
  const profile=await mkdtemp(join(parent,'ds-scope-'));
  let current='full', limitNext=false, seq=0, bound=0;
  const sessions=new Map(), starts=new Map();
  const workspaces={
    access:()=>({default_access:current}),
    async createSession(){
      const id='session-'+(++seq);
      sessions.set(id,{status:'idle',events:[]});
      if(limitNext){current='workspace';limitNext=false;}
      return {session:{id}};
    },
    async events(id){
      const {status,events}=sessions.get(id);
      return {session:{status},events,next_seq:events.length};
    },
    async turn(id,{access_level,task_context:context,text}){
      const s=sessions.get(id), run_id='run-'+(++seq);
      starts.set(context.task_id,access_level);
      s.status=text.startsWith('hold')?'running':'idle';
      if (s.status==='idle') s.events.push({seq:s.events.length+1,type:'turn/end',run_id,
        outcome:text.startsWith('fail')?'error':'completed'});
      return {run_id,access_level};
    },
    async cancel(id){sessions.get(id).status='idle';},
    async rebind(){bound++;}
  };
  const api=await createExecutionTasks({profile,workspaces,pollMs:3});
  t.after(async()=>{
    await api.close();
    const actual=await realpath(profile);
    assert.equal(actual,profile);
    assert.equal(dirname(actual),parent);
    assert.match(basename(actual),/^ds-scope-[\w-]+$/);
    await rm(actual,{recursive:true,force:true});
  });
  const owner='user',surface='chat';
  const interaction=workspace_access=>({workspace_access,surface,context_ref:'trial',tools:[]});
  const input=(task_key,workspace_access,extra={})=>({owner,workspace_id:'folder',source:'chat',surface,
    task_key,text:task_key,workspace_access,interaction:interaction(workspace_access),...extra});
  async function ready(id,status){
    for(let n=0;n<500;n++){
      const row=(await api.list(owner)).tasks.find(t=>t.id===id);
      if(row?.status===status)return row;
      await sleep(5);
    }
    assert.fail('task did not reach '+status);
  }
  async function issue(key,access,target='completed',extra={}){
    const {task}=await api.create(input(key,access,extra));
    return ready(task.id,target);
  }
  await assert.rejects(api.create(input('bad','mixed')),/workspace_access_invalid/);
  const first=await issue('ordinary','workspace');
  assert.equal(starts.get(first.id),'workspace');
  const continued=await issue('continue','full','completed',{continuation_task_id:first.id});
  assert.equal(starts.get(continued.id),'workspace');
  const parentTask=await issue('hold-a','workspace','running');
  const child=await issue('child','full','completed',{parent_task_id:parentTask.id});
  assert.equal(starts.get(child.id),'workspace');
  await api.cancel(parentTask.id,owner);
  const active=await issue('hold-b','full','running');
  assert.equal(starts.get(active.id),'full');
  await assert.rejects(api.rebind(active.id,owner,interaction('workspace')),/execution_access_changed/);
  assert.equal(bound,0);
  await api.rebind(active.id,owner,interaction('full'));
  assert.equal(bound,1);
  await api.cancel(active.id,owner);
  const retry=await issue('fail-a','workspace','failed');
  await api.resume(retry.id,owner,interaction('full'));
  const restarted=await ready(retry.id,'completed');
  assert.notEqual(restarted.run_id,retry.run_id);
  const staleStop=await api.cancelAdmission({...input('fail-a','workspace'),run_id:retry.run_id});
  assert.equal(staleStop.stale,true);
  assert.equal(staleStop.cancelled,false);
  assert.equal(staleStop.task.run_id,restarted.run_id);
  const future=input('hold-future','workspace');
  assert.deepEqual(await api.cancelAdmission({...future,run_id:'old'}),{stale:true,cancelled:false});
  const held=await issue(future.task_key,'workspace','running');
  assert.equal((await api.cancelAdmission({...future,run_id:'old'})).stale,true);
  assert.equal((await api.get(held.id,owner)).task.status,'running');
  assert.equal((await api.cancelAdmission({...future,run_id:held.run_id})).task.status,'cancelled');
  assert.equal(starts.get(retry.id),'workspace');
  const narrower=await issue('fail-b','full','failed');
  await api.resume(narrower.id,owner,interaction('workspace'));
  await ready(narrower.id,'completed');
  assert.equal(starts.get(narrower.id),'workspace');
  limitNext=true;
  const delayed=await issue('queued','full');
  assert.equal(starts.get(delayed.id),'workspace');
  const stale=await issue('another-tab','full');
  assert.equal(starts.get(stale.id),'workspace');
  current='full';
  const conflict=await issue('view','full','completed',{interaction:interaction('workspace')});
  assert.equal(starts.get(conflict.id),'workspace');
});
