/** The real driver of windows, a real program with a window, the real Host. Only the model is a stand-in (ADR-0017).
 * The other desktop tests use a driver in memory, which can show neither a window that hangs nor one that closes. */
import {test, after} from 'node:test';
import assert from 'node:assert/strict';
import {registerHooks} from 'node:module';
import {join, dirname, basename} from 'node:path';
import {pathToFileURL, fileURLToPath} from 'node:url';
import {mkdtemp, mkdir, readFile, realpath, rm, writeFile} from 'node:fs/promises';
import {readFileSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {spawn} from 'node:child_process';
import {setTimeout as delay} from 'node:timers/promises';

const skip = process.platform !== 'win32' && !process.env.DEEPSTEAM_TEST_DESKTOP && 'needs the desktop of Windows';
const root = dirname(import.meta.dirname);
const runtime = pathToFileURL(join(root,'runtime','harness')+'/').href;
const source = pathToFileURL(join(root,'integration','harness')+'/').href;
registerHooks({
  resolve(id, context, next) {
    if (context.parentURL?.startsWith(source) && !/^(\.|node:|file:)/.test(id))
      return next(id,{...context,parentURL:context.parentURL.replace(source,runtime)});
    return next(id,context);
  },
  load(url,context,next) {
    if (!url.startsWith(source) || !url.endsWith('.mjs') || url.includes('node_modules/')) return next(url,context);
    let text = readFileSync(fileURLToPath(url),'utf8');
    if (basename(fileURLToPath(url))==='host.mjs')
      text = text.replace(/^  await ctx\.plugin\((WebServer|AccountPlatform|AccountLlm),.*$/gm,'');
    if (process.env.DEEPSTEAM_TEST_DESKTOP) text = text.replace("process.platform !== 'win32'","false");
    return {format:'module',source:text,shortCircuit:true};
  }
});

const PROGRAM = `param($File, $Title)
Add-Type -AssemblyName System.Windows.Forms
$form = New-Object Windows.Forms.Form
$form.Text = $Title; $form.Width = 460; $form.Height = 300
$note = New-Object Windows.Forms.TextBox
$note.AccessibleName = 'Note'; $note.Left = 10; $note.Top = 10; $note.Width = 400
$form.Controls.Add($note)
$top = 50
function Add-Button($text, $action) {
  $button = New-Object Windows.Forms.Button
  $button.Text = $text; $button.Left = 10; $button.Top = $script:top; $button.Width = 120
  $button.Add_Click($action); $form.Controls.Add($button); $script:top += 35
}
Add-Button 'Save' { [IO.File]::WriteAllText($File, $note.Text) }
Add-Button 'Ask' { if ([Windows.Forms.MessageBox]::Show('Sure?', "$Title-ask", 'OKCancel') -eq 'OK') { [IO.File]::WriteAllText($File, 'asked') } }
Add-Button 'Hang' { Start-Sleep -Seconds 60 }
Add-Button 'Close' { $form.Close() }
[Windows.Forms.Application]::Run($form)
`;
const native = name => 'cua_driver_native__'+name;
let sequence = 0;
const tool = (name,input) => ({type:'tool_use',id:'real_'+(++sequence),name,input});
function stream(block) {
  const records = [
    {type:'message_start',message:{usage:{input_tokens:11}}},
    {type:'content_block_start',index:0,content_block:block},
    {type:'content_block_stop',index:0},
    {type:'message_delta',delta:{stop_reason:block.type==='tool_use'?'tool_use':'end_turn'},usage:{output_tokens:3}},
    {type:'message_stop'},
  ];
  return new Response(records.map(r=>'event: '+r.type+'\ndata: '+JSON.stringify(r)+'\n\n').join(''),
    {headers:{'content-type':'text/event-stream'}});
}
const textOf = body => {
  const results = body.messages.flatMap(message => Array.isArray(message.content) ? message.content : []).filter(item => item.type==='tool_result');
  const inner = results.at(-1)?.content;
  return typeof inner === 'string' ? inner : (inner ?? []).map(item => item.text ?? `[${item.type}]`).join('\n');
};

const rig = skip ? null : await start();
async function start() {
  const folder = await mkdtemp(join(await realpath(tmpdir()),'deepsteam-window-'));
  const profile = join(folder,'profile'), workspace = join(folder,'workspace');
  await mkdir(profile); await mkdir(workspace);
  await writeFile(join(folder,'program.ps1'), PROGRAM);
  process.env.DSH_HOME = profile;
  const requests = [];
  let story;
  globalThis.fetch = async (_url,init) => {
    const body = JSON.parse(init.body);
    requests.push(body);
    const next = await story.next(textOf(body));
    return stream(next.done ? {type:'text',text:'FINISHED'} : next.value);
  };
  const {createHost} = await import(source+'host.mjs');
  const {requestCredential} = await import(source+'credentials.mjs');
  const host = await createHost({profile,sessions:join(profile,'sessions'),python:'offline-only',
    async resolveWorkspaceRoute(){return {provider:'deepseek-official',model:'deepseek-flash',route_id:'fixture',
      resolved_model:{model:'deepseek-flash'},runWithCredentials:fn=>requestCredential.run({apiKey:'offline-only'},fn)};}});
  await host.workspaces.setAccess({default_access:'full'});
  const {workspace: opened} = await host.workspaces.register({path:workspace});
  const session = (await host.workspaces.createSession({workspace_id:opened.id})).session.id;
  const programs = new Set();
  /** Start the program and wait for its window. */
  async function open(title) {
    const file = join(folder,title+'.txt');
    const program = process.platform==='win32'
      ? spawn('powershell.exe',['-NoProfile','-ExecutionPolicy','Bypass','-File',join(folder,'program.ps1'),'-File',file,'-Title',title],{stdio:'inherit'})
      : spawn('xterm',['-T',title,'-e','sleep 300'],{stdio:'inherit'});
    programs.add(program);
    return {file, title, program, saved: () => readFile(file,'utf8').catch(()=>null)};
  }
  /** One question. `script` is what the stand-in model does; it gets the text of each result. */
  async function ask(script, choice, {during} = {}) {
    const from = requests.length, began = performance.now(), task = 'real_'+(++sequence);
    story = script();
    const {run_id} = await host.workspaces.turn(session,{text:task,access_level:'full',task_context:{task_id:task,
      owner:'fixture',source:'chat',conversation_id:session,native_workspace_id:'offline',
      interaction:{surface:'chat',context_ref:task,tools:[]}}});
    const watching = during?.({cancel: () => host.workspaces.cancel(session), since: () => performance.now()-began});
    for (;;) {
      const state = await host.interactions.state(session,{task_poll:true});
      for (const item of state.pending_questions) {
        const question = item.questions[0], [deny, full, background] = question.options.map(option => option.label);
        await host.interactions.answer(session,item.id,{nonce:item.answer_nonce,
          answers:[{id:question.id,selected:[{deny,full,background}[choice]]}]});
      }
      const snap = await host.workspaces.events(session);
      if (snap.session.status==='idle') {
        await watching;
        const events = snap.events.filter(event => event.run_id===run_id);
        return {requests:requests.slice(from), seconds:(performance.now()-began)/1000,
          outcome:events.findLast(event => event.type==='turn/end')?.outcome,
          results:events.filter(event => event.type==='tool/result').map(event => event.text)};
      }
      assert.ok(performance.now()-began < 150_000, 'the answer did not end');
      await delay(50);
    }
  }
  after(async () => {
    for (const program of programs) program.kill();
    await host.ctx.fiber.dispose();
    await rm(folder,{recursive:true,force:true,maxRetries:8,retryDelay:300});
  });
  return {open, ask, requests, folder};
}

const show = (name, value) => console.log(`${(performance.now()/1000).toFixed(1)}s ${name}:`, String(typeof value === 'string' ? value : JSON.stringify(value)).slice(0,7000));
const load = () => tool('load_harness_tools',{capability:'computer'});
/** Call a tool of the driver and say how long it took. */
async function* call(name, input) {
  const began = performance.now();
  const text = yield tool(native(name),input);
  show(`${name} ${JSON.stringify(input)} (${((performance.now()-began)/1000).toFixed(1)} s)`, text);
  return text;
}
const number = (text, names) => { const found = new RegExp(`(?:${names})[^0-9\\n]{0,8}(\\d+)`,'i').exec(text); return found ? Number(found[1]) : null; };
/** Wait for the window with this title; the driver names its process and its number. */
async function* find(title) {
  for (let tries=0; tries<40; tries++) {
    const text = tries ? yield tool(native('list_windows'),{}) : yield* call('list_windows',{});
    const line = text.split('\n').find(one => one.includes(title));
    if (line) return {pid:number(line,'pid'), window_id:number(line,'hwnd|xid|window_id|\\[')};
    await delay(500);
  }
  throw new Error('no window '+title);
}
async function* look(at, more={include_screenshot:false,include_accessibility_tree:true}) {
  const text = yield* call('get_window_state',{...at,...more});
  const hint = [...JSON.stringify(rig.requests.at(-1)).matchAll(/snapshot_id=\\+"(s[0-9a-f]{8})/g)].at(-1)?.[1];
  const index = label => { const line = text.split('\n').find(one => one.includes(label)); return line ? Number(/\[(?:element_index )?(\d+)\]/.exec(line)?.[1]) : null; };
  return {text, snapshot_id:hint, index};
}
const told = seen => { show('outcome', {outcome:seen.outcome, seconds:seen.seconds}); show('results', seen.results.map(one => one.slice(0,300))); };

test('background: read, write, press',{skip,timeout:170_000},async () => {
  const one = await rig.open('DeepSteam-one');
  const seen = await rig.ask(async function* () {
    show('loaded', yield load());
    const at = yield* find(one.title);
    let state = yield* look(at);
    yield* call('set_value',{...at,snapshot_id:state.snapshot_id,element_index:state.index('Note'),value:'渗透压 37 ℃'});
    state = yield* look(at);
    yield* call('click',{...at,snapshot_id:state.snapshot_id,element_index:state.index('Save'),delivery_mode:'background'});
    await delay(1000);
    show('saved', await one.saved());
    state = yield* look(at);
    yield* call('type_text',{...at,snapshot_id:state.snapshot_id,element_index:state.index('Note'),text:' and more',delivery_mode:'background'});
    state = yield* look(at);
    yield* call('click',{...at,snapshot_id:state.snapshot_id,element_index:state.index('Save'),delivery_mode:'background'});
    await delay(1000);
    show('saved', await one.saved());
  },'background');
  told(seen);
  show('tools', JSON.stringify(seen.requests.at(-1).tools).length + ' of ' + seen.requests.at(-1).tools.length + '; before ' + JSON.stringify(seen.requests[0].tools).length);
});

test('full: a picture, typing, a question of the program, the window closes',{skip,timeout:170_000},async () => {
  const two = await rig.open('DeepSteam-two');
  const seen = await rig.ask(async function* () {
    show('loaded', yield load());
    const at = yield* find(two.title);
    let state = yield* look(at,{});
    yield* call('click',{...at,snapshot_id:state.snapshot_id,element_index:state.index('Note')});
    state = yield* look(at,{});
    yield* call('type_text',{...at,snapshot_id:state.snapshot_id,element_index:state.index('Note'),text:'typed in full 你好'});
    state = yield* look(at);
    yield* call('click',{...at,snapshot_id:state.snapshot_id,element_index:state.index('Save'),delivery_mode:'foreground'});
    await delay(1000);
    show('saved', await two.saved());
    for (const mode of [{}, {delivery_mode:'background'}]) {
      state = yield* look(at);
      yield* call('click',{...at,snapshot_id:state.snapshot_id,element_index:state.index('Ask'),...mode});
      const dialog = yield* find(two.title+'-ask');
      state = yield* look(dialog);
      yield* call('click',{...dialog,snapshot_id:state.snapshot_id,element_index:state.index('OK'),...mode});
      await delay(1000);
      show('saved', await two.saved());
    }
    state = yield* look(at);
    yield* call('click',{...at,snapshot_id:state.snapshot_id,element_index:state.index('"Close"')});
    await delay(1500);
    yield* look(at);
    yield* call('click',{...at,snapshot_id:state.snapshot_id,element_index:state.index('Save')});
    yield* call('click',{...at,x:20,y:20});
    yield* call('type_text',{...at,text:'lost'});
    yield* call('launch_app',{name:'no-such-program-here'});
  },'full');
  told(seen);
});

test('Notepad',{skip,timeout:170_000},async () => {
  const file = join(rig.folder,'note.txt');
  await writeFile(file,'old');
  const seen = await rig.ask(async function* () {
    yield load();
    yield* call('launch_app',{name:'notepad',args:[file]});
    const pad = yield* find('note');
    let state = yield* look(pad);
    yield* call('type_text',{...pad,snapshot_id:state.snapshot_id,element_index:state.index('Text Editor'),text:'hello 你好 '});
    state = yield* look(pad);
    yield* call('set_value',{...pad,snapshot_id:state.snapshot_id,element_index:state.index('Text Editor'),value:'set 渗透压'});
    state = yield* look(pad);
    yield* call('hotkey',{...pad,keys:['ctrl','s'],delivery_mode:'foreground'});
    await delay(1000);
    show('file', await readFile(file,'utf8'));
    yield* call('invoke_menu',{...pad,path:['File','Save']});
    await delay(1000);
    show('file', await readFile(file,'utf8'));
  },'full');
  told(seen);
  show('schemas', seen.requests.at(-1).tools.filter(one => /launch_app|invoke_menu|hotkey/.test(one.name)));
});

test('a window that hangs, without a stop',{skip,timeout:170_000},async () => {
  const five = await rig.open('DeepSteam-five');
  told(await rig.ask(async function* () {
    yield load();
    const at = yield* find(five.title);
    const state = yield* look(at);
    yield* call('click',{...at,snapshot_id:state.snapshot_id,element_index:state.index('Hang')});
    yield* look(at);
    yield* look(at,{});
    yield* call('list_windows',{});
  },'full'));
});

test('a window that hangs, and a stop',{skip,timeout:170_000},async () => {
  const three = await rig.open('DeepSteam-three');
  let hanging;
  const seen = await rig.ask(async function* () {
    show('loaded', yield load());
    const at = yield* find(three.title);
    const state = yield* look(at);
    hanging = performance.now();
    yield* call('click',{...at,snapshot_id:state.snapshot_id,element_index:state.index('Hang'),delivery_mode:'background'});
    yield* look(at);
    yield* look(at,{});
  },'full',{async during({cancel}) {
    while (!hanging) await delay(50);
    await delay(12_000);
    const began = performance.now();
    show('cancel', await cancel());
    show('cancel took', (performance.now()-began)/1000);
  }});
  told(seen);
});

test('the next question has the desktop again',{skip,timeout:170_000},async () => {
  const four = await rig.open('DeepSteam-four');
  const seen = await rig.ask(async function* () {
    show('loaded', yield load());
    const at = yield* find(four.title);
    let state = yield* look(at);
    yield* call('set_value',{...at,snapshot_id:state.snapshot_id,element_index:state.index('Note'),value:'again'});
    state = yield* look(at);
    yield* call('click',{...at,snapshot_id:state.snapshot_id,element_index:state.index('Save'),delivery_mode:'background'});
    await delay(1000);
    show('saved', await four.saved());
  },'background');
  told(seen);
});

test('no',{skip,timeout:60_000},async () => {
  told(await rig.ask(async function* () { yield load(); yield load(); yield tool(native('list_windows'),{}); },'deny'));
});
