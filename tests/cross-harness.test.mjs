/** Scripted model transport. Only isolated task and question journals are used. */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { mkdtemp,mkdir,realpath,rm } from 'node:fs/promises';
import { registerHooks } from 'node:module';
import { tmpdir } from 'node:os';
import { dirname,join } from 'node:path';
import { pathToFileURL } from 'node:url';
import { setTimeout as delay } from 'node:timers/promises';
import { openStateJournal } from '../integration/harness/state_files.mjs';
const root = dirname(import.meta.dirname);
const source = pathToFileURL(join(root,'integration','harness')+'/').href;
const runtime = pathToFileURL(join(root,'runtime','harness')+'/').href;
registerHooks({resolve(id, context, next) {
  if (context.parentURL?.startsWith(source)&&!id.startsWith('.')&&!id.startsWith('node:')) {
    return next(id,{ ...context, parentURL:context.parentURL.replace(source, runtime)});
  }
  return next(id,context);
}});
test('only an exact acknowledgment of a child settlement is folded in the same run', async () => {
  const {settlementProjection} = await import('../integration/harness/workspaces.mjs');
  const reply = (seq, text) => ({seq,type:'assistant/message',
    data:{message:{content:[{type:'text',text}]},usage:{outputTokens:2}}});
  const notice = {seq:4,type:'user/message',data:{source:{kind:'subagent-settled'}}};
  const runs = [{run_id:'one',start_seq:0},{run_id:'two',start_seq:10}];
  const guard = settlementProjection(runs,{run_id:'one',start_seq:5});
  assert.equal(guard.observe(reply(1,'Result')),false);
  guard.observe(notice);
  assert.equal(guard.liveText('Res'),'');
  assert.equal(guard.liveText('Result updated'),'Result updated');
  const repeated = reply(6,'Result');
  assert.equal(guard.observe(repeated),true);
  assert.equal(repeated.data.message.content[0].text,'Result');
  assert.equal(repeated.data.usage.outputTokens,2);
  guard.observe({...notice,seq:7});
  assert.equal(guard.observe(reply(8,'A different answer')),false);
  guard.observe({...notice,seq:9});
  assert.equal(guard.observe(reply(10,'A different answer')),false);
  for (const other of [{type:'user/message',data:{source:{kind:'user'}}},{type:'tool/call'},{type:'tool/result'}]) {
    const reset=settlementProjection(runs);
    reset.observe(reply(1,'Yes'));
    reset.observe(notice);
    reset.observe({seq:5,...other});
    assert.equal(reset.observe(reply(6,'Yes')),false);
  }
});

test('stopping an interrupted task retires only its own restored questions', async t => {
  const previousHome = process.env.DSH_HOME;
  const parent=await realpath(tmpdir());
  const dir=await mkdtemp(join(parent,'deepsteam-cross-harness-'));
  const profile=join(dir,'profile'),folder=join(dir,'workspace');
  await mkdir(profile); await mkdir(folder);
  process.env.DSH_HOME=profile;
  function scriptedReply(block) {
    const events=[
      {type:'message_start',message:{usage:{input_tokens:10}}},
      {type:'content_block_start',index:0,content_block:block},
      {type:'content_block_stop',index:0},
      {type:'message_delta',delta:{stop_reason:block.type==='tool_use'?'tool_use':'end_turn'},usage:{output_tokens:3}},
      {type:'message_stop'},
    ];
    return new Response(events.map(e=>'event: '+e.type+'\ndata: '+JSON.stringify(e)+'\n\n').join(''),{headers:{'content-type':'text/event-stream'}});
  }
  const requests=[],replies=[];
  t.mock.method(globalThis,'fetch',async (url,opts)=>{
    assert.match(String(url),/\/messages$/);
    assert.ok(replies.length,'Unexpected model request');
    requests.push(JSON.parse(opts.body));
    return scriptedReply(replies.shift());
  });
  const { createHost }=await import('../integration/harness/host.mjs');
  const { requestCredential }=await import('../integration/harness/credentials.mjs');
  const open = ()=>createHost({profile,sessions:join(profile,'sessions'),port:0,python:join(root,'runtime','python','python.exe'),
    credentialHelper:join(root,'integration','harness','credential_store.py'),
    async resolveWorkspaceRoute(){return {provider:'deepseek-official',model:'deepseek-flash',route_id:'dsroute_fixture',
       resolved_model:{model:'deepseek-flash'},runWithCredentials:fn=>requestCredential.run({apiKey:'fixture'},fn)};}
  });
  let host;
  async function restart(){
    await host.tasks.close();
    await host.ctx.fiber.dispose();host=undefined;
    host=await open();
  }
  async function waitTask(task,status) {
    for(let i=0;i<250;i++) {
      const poll=await host.tasks.get(task.id,task.owner);
      if(poll.task.status===status)return poll;
      if(['failed','cancelled','completed'].includes(poll.task.status))throw Error('Unexpected status '+JSON.stringify(poll.task.error||poll.task.status));
      await delay(20);
    }
    throw Error('Timed out awaiting '+status);
  }
  try{
    host=await open();
    const {workspace}=await host.workspaces.register({path:folder});
    const ask = {type:'tool_use',id:'call0',name:'ask_user_question',input:{questions:[{id:'q1',question:'Fixture?'}]}};
    const answer = {type:'text',text:'got reply'};
    const input = (id, conversation = id) => ({
      owner:'fixture',task_key:id,workspace_id:workspace.id,native_workspace_id:'native',text:'Ask me.',source:'chat',
      surface:'chat',conversation_id:conversation,
      interaction:{surface:'chat',tools:[],output_dir:folder,context_ref:id,native_branch:{turn:id,path:'test-path'},
        binding_identity:{owner:'fixture',workspace:'native',conversation}},
    });
    const question = async input => {
      replies.push(ask);
      const {task} = await host.tasks.create(input);
      const pending = await waitTask(task,'awaiting_input');
      const card = pending.capabilities.pending_questions[0];
      assert.equal(card.status,'open');
      assert.equal(card.binding,undefined);
      return {task:pending.task,session:pending.task.session_id,id:card.id};
    };
    const cards = async session => (await host.interactions.state(session,{task_poll:true})).pending_questions;
    const reply = card => host.interactions.answer(card.session,card.id,{answers:[{id:'q1',selected:[],custom:'fixture'}]});
    const cancel = card => host.tasks.cancel(card.task.id,'fixture');
    const first = await question(input('first'));
    const valid = await question(input('valid'));
    const prior = await question(input('prior'));
    await restart();
    assert.equal((await host.tasks.get(first.task.id,'fixture')).task.status,'interrupted');
    assert.equal((await cards(first.session))[0].status,'continued');
    assert.equal((await cancel(first)).task.status,'cancelled');
    assert.deepEqual(await cards(first.session),[]);
    await assert.rejects(reply(first),{code:'QUESTION_STALE'});
    assert.equal(requests.length,3);

    // 停止を保存した直後、タスクとの関連付けがない旧形式の記録を更新する前の異常終了を再現する。
    await host.ctx.fiber.dispose();
    host = undefined;
    const saved=await openStateJournal(join(profile,'interaction-state.jsonl'));
    const stale=saved.entries.get('questions:'+first.id);
    assert.equal(stale.status,'cancelled');
    assert.equal(stale.binding.task_id,first.task.id);
    delete stale.binding;
    stale.status='continued';
    await saved.save([['questions:'+first.id,stale]]);
    host=await open();
    assert.deepEqual(await cards(first.session),[]);
    await assert.rejects(reply(first),{code:'QUESTION_STALE'});
    assert.equal((await cards(valid.session))[0].id,valid.id);
    assert.equal(requests.length,3);

    // 同じセッションでも新しい質問が別のタスクに属する場合がある。
    const next = await question({...input('next','prior'),continuation_task_id:prior.task.id});
    assert.equal(next.session,prior.session);
    await cancel(prior);
    assert.equal((await cards(next.session))[0].id,next.id);
    await assert.rejects(reply(prior),{code:'QUESTION_STALE'});
    replies.push(answer);
    assert.equal((await reply(next)).accepted,true);
    await waitTask(next.task,'completed');
    await t.test('Continue tracks the authenticated branch across two disconnections', async () => {
      const original = input('valid');
      const child = (parent, turn) => ({
        ...original.interaction, context_ref:turn,
        native_branch:{turn,path:'path-'+turn,parent_turn:parent.turn,parent_path:parent.path,unfinished:true},
      });
      const resume = data => host.tasks.resume(valid.task.id,'fixture',data);
      const rebind = data => host.tasks.rebind(valid.task.id,'fixture',data);
      const second = child(original.interaction.native_branch,'second');
      const invalid = {code:'execution_source_context_changed'};
      await assert.rejects(resume({...second,binding_identity:{...second.binding_identity,workspace:'other'}}),invalid);
      await assert.rejects(resume({...second,native_branch:{...second.native_branch,parent_path:'sibling'}}),invalid);
      await assert.rejects(resume({...second,native_branch:{...second.native_branch,regenerate:true}}),invalid);
      await assert.rejects(resume({...second,disabled_tools:['web_search']}),{code:'execution_tool_catalog_changed'});
      await assert.rejects(host.tasks.resume(valid.task.id,'other',second),{code:'execution_task_missing'});
      replies.push(ask);
      const advancing = resume(second);
      const sibling = rebind(child(original.interaction.native_branch,'sibling'));
      await assert.rejects(sibling,invalid);
      const accepted = await advancing;
      assert.deepEqual(accepted.task.resume_binding.native_branch,second.native_branch);
      const waiting = await waitTask(valid.task,'awaiting_input');
      assert.equal(waiting.task.session_id,valid.session);
      const repeat = await resume({...second,context_ref:'again'});
      assert.equal(repeat.reused,true);
      assert.equal(repeat.task.run_id,waiting.task.run_id);
      assert.equal((await host.tasks.create(original)).reused,true);
      await assert.rejects(host.tasks.create({...original,interaction:second}),{code:'execution_task_key_conflict'});
      assert.equal(requests.length,6);
      await restart();
      const restored = (await host.tasks.list('fixture')).tasks.find(task => task.id === valid.task.id);
      assert.equal(restored.status,'interrupted');
      assert.deepEqual(restored.resume_binding.native_branch,second.native_branch);
      const third = child(second.native_branch,'third');
      replies.push(answer);
      await resume(third);
      const recovered=await waitTask(valid.task,'completed');
      assert.equal(recovered.task.result,answer.text);
      assert.deepEqual(recovered.task.resume_binding.native_branch,third.native_branch);
      const fourth = child(third.native_branch,'fourth');
      fourth.native_branch.unfinished = false;
      replies.push(answer);
      const {task} = await host.tasks.create({...input('fourth','valid'),interaction:fourth});
      const follow = await waitTask(task,'completed');
      assert.equal(follow.task.session_id,valid.session);
      assert.equal(requests.length,8);
      assert.equal(replies.length,0);
    });
  } finally {
    await host?.ctx.fiber.dispose();
    if (previousHome === undefined) delete process.env.DSH_HOME;
    else process.env.DSH_HOME=previousHome;
    const actual = await realpath(dir);
    assert.equal(actual,dir);
    assert.equal(dirname(actual),parent);
    assert.ok(actual.startsWith(join(parent,'deepsteam-cross-harness-')));
    await rm(actual,{recursive:true,force:true});
  }
});
