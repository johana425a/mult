// Standalone Workspace Agent. Render the installed card in memory and submit
// through the real Host route and answer validator. No desktop provider loads.
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const {readFileSync,readdirSync} = require('node:fs');
const {createRequire} = require('node:module');
const {join,resolve} = require('node:path');
const {setImmediate:tick} = require('node:timers/promises');

const base=resolve(__dirname,'..');
const frontend=resolve(base,require('../runtime/native-frontend.json').root);
const load=createRequire(join(frontend,'package.json'));
const {JSDOM}=load('jsdom');
const dom=new JSDOM('<html><body></body></html>',{url:'https://workspace.invalid/'});
globalThis.window=dom.window;
globalThis.document=dom.window.document;
globalThis.IS_REACT_ACT_ENVIRONMENT=true;
const React=load('react'), jsx=load('react/jsx-runtime');
const {createRoot}=load('react-dom/client');
test.after(()=>dom.window.close());

const text=file=>readFileSync(file,'utf8').replaceAll('\r\n','\n');
const source=text(join(base,'integration/frontend/workspace_interactions.js')).trim();
const pages=join(frontend,'.next-contest/static/chunks/app/(workspace)/workspace-agent');
const chunks=readdirSync(pages).filter(n=>/^page-[a-f0-9]+\.js$/.test(n));
assert.ok(chunks.some(name=>text(join(pages,name)).includes(source)),
  'The shipped standalone workspace card must contain the source being tested');
const createPanel=Function('setTimeout','clearTimeout',source+'\nreturn createWorkspaceInteractions;')(()=>0,()=>{});
const labels={
  en:['Keep desktop off','Allow this task','Background window actions only'],
  zh:['不允许','允许本次任务','仅允许后台窗口操作'],
};
const act=fn=>React.act(async()=>{fn();await tick();});

for (const [lang,options] of Object.entries(labels)) {
  for (const index of [2,1,0,'cancel','continued']) {
    test('standalone desktop consent '+lang+' / '+index,async t=>{
      const {interactionRequest}=await import('../runtime/harness/interaction_http.mjs');
      const {validateAnswers}=await import('../runtime/harness/interaction_surfaces.mjs');
      document.documentElement.lang=lang;
      const q={id:'desktop_permission',question:'Desktop?',multiSelect:false,options:options.map(label=>({label}))};
      const record={id:'question_42',session_id:'workspace-test',seq:2,
        status:index==='continued'?'continued':'open',questions:[q]};
      const posted=[];
      const host={
        state:async id=>({session_id:id,plan:{active:false},pending_questions:posted.length?[]:[record]}),
        answer:async (session_id,question_id,body)=>{
          assert.equal(session_id,record.session_id);
          assert.equal(question_id,record.id);
          if (!body.cancel) validateAnswers(record.questions,body.answers);
          posted.push(body);
          return {session_id,question_id,accepted:true};
        }
      };
      const api={
        RL:body=>({body:JSON.stringify(body),method:'POST'}),
        async O1(path,{method='GET',body,signal}) {
          assert.ok(path.startsWith('/harness/sessions/workspace-test/'));
          const url=new URL(path,'https://workspace.invalid');
          const r=await interactionRequest(host,method,url.pathname.slice(8),url.searchParams,body&&JSON.parse(body),signal);
          return r.value;
        }
      };
      const panel=createPanel(React,jsx,api,s=>s);
      const elem=document.body.appendChild(document.createElement('div'));
      const root=createRoot(elem);
      t.after(async()=>{await React.act(async()=>root.unmount());elem.remove();});
      await act(()=>root.render(jsx.jsx(panel,{sessionId:record.session_id,running:true})));
      const inputs=[...elem.querySelectorAll('input[type=radio]')];
      assert.deepEqual(inputs.map(i=>i.closest('label').textContent),options);
      assert.equal(elem.querySelector('textarea,input:checked,input[type=checkbox]'),null);
      const buttons=[...elem.querySelectorAll('button')];
      const confirm=buttons.find(b=>b.textContent===(lang==='zh'?'确认选择':'Confirm selection'));
      const cancel=buttons.find(b=>b.textContent===(lang==='zh'?'取消提问':'Cancel question'));
      if (index==='continued') {
        assert.ok(inputs.every(i=>i.disabled));
        assert.equal(confirm,undefined);
      } else {
        assert.equal(confirm.disabled,true);
        await act(()=>inputs[1].click());
        await act(()=>inputs[index==='cancel'?2:index].click());
        assert.equal(elem.querySelectorAll('input:checked').length,1);
        assert.equal(confirm.disabled,false);
        assert.equal(posted.length,0);
      }
      const button=typeof index==='number'?confirm:cancel;
      await act(()=>{button.click();button.click();});
      assert.deepEqual(posted,[button===cancel?{cancel:true}:{answers:[{id:q.id,selected:[options[index]]}]}]);
      assert.equal(elem.querySelector('fieldset'),null);
      for (const selected of [[options[1],options[2]],[options[2],options[2]],['arbitrary']]) {
        assert.throws(()=>validateAnswers([q],[{id:q.id,selected}]),{code:'QUESTION_ANSWER_INVALID'});
      }
    });
  }
}
