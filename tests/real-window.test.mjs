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
import {randomBytes} from 'node:crypto';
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
Add-Button 'Hang' { Start-Sleep -Seconds 14 }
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
  let story, failed;
  globalThis.fetch = async (_url,init) => {
    const body = JSON.parse(init.body);
    requests.push(body);
    let next;
    try { next = await story.next(textOf(body)); }
    catch (error) { failed ??= error; next = {done:true}; }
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
        if (failed) { const error = failed; failed = undefined; throw error; }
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
  return {open, ask, requests, folder, programs};
}

const load = () => tool('load_harness_tools',{capability:'computer'});
const offered = seen => seen.requests.at(-1).tools.map(one => one.name).filter(name => name.startsWith(native(''))).map(name => name.slice(native('').length)).sort();
/** Call a tool of the driver. The printed line shows, when a check fails, what the driver said before. */
async function* call(name, input) {
  const began = performance.now();
  const text = yield tool(native(name),input);
  const seconds = (performance.now()-began)/1000;
  console.log(`${name} ${JSON.stringify(input)} (${seconds.toFixed(1)} s): ${text.slice(0,2500)}`);
  // The driver gives up on a program after some seconds; no single step may hold the answer.
  assert.ok(seconds < 12, `${name} took ${seconds} s`);
  return text;
}
/** Wait for the window with this title. */
async function* find(title) {
  let text;
  for (let tries=0; tries<20; tries++) {
    text = yield tool(native('list_windows'),{});
    const found = /\(pid (\d+)\) .*\[window_id: (\d+)\]/.exec(text.split('\n').find(one => one.includes(`"${title}"`)) ?? '');
    if (found) return {pid:Number(found[1]), window_id:Number(found[2])};
    await delay(500);
  }
  assert.fail(`no window "${title}" in ${text}`);
}
/** Read a window. `token` names the control with this label, as the hint for the model describes it. */
async function* look(at, more={include_screenshot:false,include_accessibility_tree:true}) {
  const text = yield* call('get_window_state',{...at,...more});
  const snapshot = /snapshot_id=(s[0-9a-f]{8})/.exec(text)?.[1];
  return {text, token(label) {
    const row = /\[(\d+)\]/.exec(text.split('\n').find(one => one.includes(label)) ?? '')?.[1];
    assert.ok(snapshot && row, `no control ${label} in ${text}`);
    return `${snapshot}:${row}`;
  }};
}
async function holds(read, wanted) {
  let now;
  for (let tries=0; tries<30; tries++) { if ((now = await read()) === wanted) return; await delay(200); }
  assert.equal(now, wanted);
}

test('in the background: read, fill in, press; nothing in the foreground',{skip,timeout:120_000},async () => {
  const one = await rig.open('DeepSteam-one');
  const seen = await rig.ask(async function* () {
    assert.match(yield load(), /"status":"ready","desktop_mode":"background"/);
    const at = yield* find(one.title);
    let state = yield* look(at);
    yield* call('set_value',{...at,element_token:state.token('"Note"'),value:'渗透压 37 ℃'});
    state = yield* look(at);
    assert.match(state.text, /渗透压 37 ℃/);
    const save = state.token('"Save"');
    assert.match(yield* call('click',{...at,element_token:save,delivery_mode:'foreground'}), /Only background window controls are authorized/);
    state = yield* look(at);
    yield* call('click',{...at,element_token:state.token('"Save"'),delivery_mode:'background'});
    await holds(one.saved, '渗透压 37 ℃');
    assert.match(yield* call('click',{...at,element_token:save,delivery_mode:'background'}), /Only background window controls are authorized/);
    state = yield* look(at);
    yield* call('type_text',{...at,element_token:state.token('"Note"'),text:' and more',delivery_mode:'background'});
    state = yield* look(at);
    yield* call('click',{...at,element_token:state.token('"Save"'),delivery_mode:'background'});
    await holds(one.saved, '渗透压 37 ℃ and more');
  },'background');
  assert.equal(seen.outcome,'completed');
  assert.deepEqual(offered(seen),['click','get_window_state','list_windows','set_value','type_text']);
});

test('the whole desktop: a picture, a question of the program, a window that closes, a program that is missing',{skip,timeout:120_000},async () => {
  const two = await rig.open('DeepSteam-two');
  const seen = await rig.ask(async function* () {
    assert.match(yield load(), /"status":"ready","desktop_mode":"full"/);
    const at = yield* find(two.title);
    let state = yield* look(at,{});
    assert.match(state.text, /Image sha256:/);
    yield* call('type_text',{...at,element_token:state.token('"Note"'),text:'typed in full 你好'});
    state = yield* look(at);
    yield* call('click',{...at,element_token:state.token('"Save"'),delivery_mode:'foreground'});
    await holds(two.saved, 'typed in full 你好');
    // Pressed through the accessibility interface, the program answers nobody until its question is
    // answered: the click returns, the picture shows the question, and a key answers it.
    state = yield* look(at);
    assert.match(yield* call('click',{...at,element_token:state.token('"Ask"')}), /usually means it opened a modal dialog/);
    let question = yield* find(two.title+'-ask');
    assert.match((yield* look(question,{})).text, /Image sha256:/);
    yield* call('press_key',{...question,key:'enter',delivery_mode:'foreground'});
    await holds(two.saved, 'asked');
    await writeFile(two.file,'');
    // Pressed with the mouse, the question can be read and answered like any window.
    state = yield* look(at);
    yield* call('click',{...at,element_token:state.token('"Ask"'),delivery_mode:'foreground'});
    question = yield* find(two.title+'-ask');
    state = yield* look(question);
    yield* call('click',{...question,element_token:state.token('Button "OK"')});
    await holds(two.saved, 'asked');
    state = yield* look(at);
    const save = state.token('"Save"');
    yield* call('click',{...at,element_token:state.token('Button "Close" [id=')});
    await delay(1500);
    assert.match(yield* call('get_window_state',{...at}), /No window with window_id/);
    assert.match(yield* call('click',{...at,element_token:save}), /Stale or mismatched desktop target/);
    assert.match(yield* call('type_text',{...at,text:'lost'}), /closed, stale, or invalid/);
    assert.match(yield* call('launch_app',{name:'no-such-program-here'}), /was not found/);
  },'full');
  assert.equal(seen.outcome,'completed');
  const names = offered(seen);
  assert.equal(names.length, 22);
  assert.ok(!names.some(name => /record|install|kill|browser|page/.test(name)), names.join(' '));
});

test('Notepad: write, save, save under a Chinese name',{skip:skip || process.platform!=='win32' && 'needs Notepad',timeout:120_000},async () => {
  const file = join(rig.folder,'old.txt'), fresh = join(rig.folder,'新的笔记.txt');
  await writeFile(file,'old');
  rig.programs.add(spawn('notepad.exe',[file],{stdio:'ignore'}));
  const seen = await rig.ask(async function* () {
    yield load();
    const pad = yield* find('old.txt - Notepad');
    let state = yield* look(pad);
    yield* call('set_value',{...pad,element_token:state.token('Edit "Text Editor"'),value:'渗透压 '});
    assert.match(yield* call('hotkey',{...pad,keys:['ctrl','s']}), /delivery_mode:"foreground"/);
    yield* call('hotkey',{...pad,keys:['ctrl','s'],delivery_mode:'foreground'});
    await holds(() => readFile(file,'utf8'), '渗透压 ');
    yield* call('hotkey',{...pad,keys:['ctrl','shift','s'],delivery_mode:'foreground'});
    const dialog = yield* find('Save As');
    state = yield* look(dialog);
    yield* call('set_value',{...dialog,element_token:state.token('Edit "File name:"'),value:fresh});
    state = yield* look(dialog);
    yield* call('click',{...dialog,element_token:state.token('Button "Save"')});
    await holds(() => readFile(fresh,'utf8').catch(() => null), '渗透压 ');
  },'full');
  assert.equal(seen.outcome,'completed');
});

// At home DeepSteam runs with ordinary rights, and the driver starts programs only then. The runner is an
// administrator, so an account without rights is made for this one test, on GitHub's machines only.
test('with ordinary rights: open a program, a file, a missing program',{skip:process.platform!=='win32' || !process.env.GITHUB_ACTIONS ? 'only on a machine of GitHub' : false,timeout:120_000},async t => {
  const user = 'deepsteam_t', password = 'Ds-' + randomBytes(12).toString('hex') + '!7';
  const folder = join(process.env.PUBLIC,'deepsteam-launch-'+randomBytes(4).toString('hex')), out = join(folder,'out.txt'), note = join(folder,'笔记.txt');
  const run = (file, args, more={}) => new Promise((resolve, reject) => { const child = spawn(file,args,{stdio:['ignore','inherit','inherit'],...more}); child.on('error',reject); child.on('exit',resolve); });
  t.after(async () => {
    await run('taskkill.exe',['/F','/T','/FI',`USERNAME eq ${user}`]);
    await run('net.exe',['user',user,'/delete']);
    await rm(folder,{recursive:true,force:true,maxRetries:8,retryDelay:300});
  });
  await mkdir(folder); await writeFile(note,'第一行'); await writeFile(out,'');
  await writeFile(join(folder,'launch.mjs'),`import {appendFileSync} from 'node:fs';
const say = value => appendFileSync(${JSON.stringify(out)}, JSON.stringify(value)+'\\n');
try {
  const {CuaDriver} = await import(${JSON.stringify(import.meta.resolve(runtime+'node_modules/@trycua/cua-driver/dist/index.js'))});
  const driver = CuaDriver.create(undefined);
  const call = async (name, args) => {
    const began = Date.now();
    try { say([name, args, Date.now()-began, JSON.parse((await driver.callTool(name,JSON.stringify(args))).rawJson).content.map(one => one.text ?? one.type).join(' ').slice(0,1500), Date.now()-began]); }
    catch (error) { say([name, args, Date.now()-began, String(error)]); }
  };
  await call('launch_app',{name:'notepad'});
  await call('launch_app',{name:'notepad',additional_arguments:[${JSON.stringify(note)}]});
  await call('launch_app',{launch_path:'C:\\\\Windows\\\\System32\\\\charmap.exe'});
  await call('launch_app',{name:'no-such-program'});
  await new Promise(resolve => setTimeout(resolve,2000));
  await call('list_windows',{});
  await driver.shutdown();
} catch (error) { say(String(error?.stack ?? error)); }
say('END'); process.exit(0);
`);
  assert.equal(await run('net.exe',['user',user,password,'/add']),0);
  await run('icacls.exe',[folder,'/grant','*S-1-1-0:(OI)(CI)F']);
  await run('powershell.exe',['-NoProfile','-Command',`$c = New-Object System.Management.Automation.PSCredential($env:DS_USER, (ConvertTo-SecureString $env:DS_PASSWORD -AsPlainText -Force)); Start-Process -FilePath $env:DS_NODE -ArgumentList ('"' + $env:DS_SCRIPT + '"') -Credential $c -WorkingDirectory $env:DS_FOLDER -LoadUserProfile`],
    {env:{...process.env,DS_USER:user,DS_PASSWORD:password,DS_NODE:process.execPath,DS_SCRIPT:join(folder,'launch.mjs'),DS_FOLDER:folder}});
  for (let tries=0; tries<120 && !(await readFile(out,'utf8')).includes('END'); tries++) await delay(500);
  console.log(await readFile(out,'utf8'));
});

test('a window that hangs: the answer goes on, and a stop ends it at once',{skip,timeout:120_000},async () => {
  const three = await rig.open('DeepSteam-three');
  await rig.ask(async function* () {
    yield load();
    const at = yield* find(three.title);
    const state = yield* look(at);
    assert.match(yield* call('click',{...at,element_token:state.token('"Hang"')}), /had not returned after/);
    assert.match((yield* look(at)).text, /PARTIAL TREE/);
  },'full');
  const four = await rig.open('DeepSteam-four');
  let hanging, stopped;
  const seen = await rig.ask(async function* () {
    yield load();
    const at = yield* find(four.title);
    const state = yield* look(at);
    hanging = true;
    yield tool(native('click'),{...at,element_token:state.token('"Hang"'),delivery_mode:'background'});
    assert.fail('the answer went on after the stop');
  },'full',{async during({cancel, since}) {
    while (!hanging) await delay(50);
    await delay(1500);
    stopped = since();
    await cancel();
    assert.ok(since()-stopped < 1000, 'the stop waited for the window');
  }});
  assert.equal(seen.outcome,'aborted');
  assert.ok(seen.seconds*1000-stopped < 3000, `the answer ended ${seen.seconds*1000-stopped} ms after the stop`);
});

test('the next question gets the desktop again, after it has asked again',{skip,timeout:120_000},async () => {
  const five = await rig.open('DeepSteam-five');
  const refused = await rig.ask(async function* () {
    assert.match(yield load(), /"status":"denied"/);
    assert.match(yield tool(native('list_windows'),{}), /Desktop access is not active in this turn/);
  },'deny');
  assert.equal(refused.outcome,'completed');
  assert.deepEqual(offered(refused),[]);
  const seen = await rig.ask(async function* () {
    assert.match(yield tool(native('list_windows'),{}), /Desktop access is not active in this turn/);
    assert.match(yield load(), /"status":"ready"/);
    const at = yield* find(five.title);
    let state = yield* look(at);
    yield* call('set_value',{...at,element_token:state.token('"Note"'),value:'again'});
    state = yield* look(at);
    yield* call('click',{...at,element_token:state.token('"Save"'),delivery_mode:'background'});
    await holds(five.saved, 'again');
  },'background');
  assert.equal(seen.outcome,'completed');
});
