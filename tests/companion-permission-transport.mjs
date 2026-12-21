// Test-only SDK transport. The actual permission engine and local shell stay in use.
import {appendFileSync, readFileSync} from 'node:fs';
import {registerHooks, syncBuiltinESMExports} from 'node:module';
import {basename, isAbsolute, join, relative} from 'node:path';
import net from 'node:net';
import cp from 'node:child_process';

const log = process.env.HARNESS_FIXTURE_LOG;
const modePath = process.env.HARNESS_FIXTURE_MODE;
const host = join(import.meta.dirname, '..', 'runtime', 'harness');
for (const file of [log, modePath, process.env.DEEPSTEAM_HARNESS_PROFILE]) {
  if (!file || isAbsolute(relative(process.cwd(), file)) || relative(process.cwd(), file).startsWith('..'))
    throw Error('Isolated fixture required');
}
function note(data) { appendFileSync(log, JSON.stringify(data) + '\n'); }
function blocked(kind) {
  note({blocked:kind});
  throw Error('Permission test blocked ' + kind);
}
registerHooks({
  resolve(id, context, next) {
    if (/cua-driver-native|@trycua|dsh-experimental-computer-use|playwright-mcp/.test(id))
      blocked('desktop or browser driver');
    return next(id, context);
  },
});
const connect = net.Socket.prototype.connect;
net.Socket.prototype.connect = function(...args) {
  const options = Array.isArray(args[0]) ? args[0][0] : args[0];
  const address = typeof options === 'object' ? options.host : args[1];
  if (!['127.0.0.1', '::1'].includes(address)) blocked('non-loopback socket');
  return connect.apply(this, args);
};

// Check the argv at the actual Windows subprocess boundary. Only a fixed
// integer expression can run. Count starts even if tool output is discarded.
const command = 'Write-Output (817 * 463)';
const preamble = '[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false); $OutputEncoding = [System.Text.UTF8Encoding]::new($false); ';
const runner = join(host, 'node_modules', '@deepseek-ai', 'dsh-subprocess-local', 'lib', 'runner.js');
const spawn = cp.spawn;
cp.spawn = function(file, argv, options) {
  const helper = file === process.env.DEEPSTEAM_HARNESS_PYTHON &&
    JSON.stringify(argv) === JSON.stringify(['-I', '-B', join(host,'credential_store.py')]);
  if (!helper) {
    const shell = argv?.[2] ?? '';
    // The Harness session may consult git before tracking file changes.
    // The empty synthetic folder has no repository. No git command is needed.
    if (file === process.execPath && argv[0] === runner && argv[1] === '--' &&
        /^git(\.exe)?$/i.test(basename(shell)))
      throw Object.assign(Error('No git in synthetic workspace'), {code:'ENOENT'});
    const exact = [runner, '--', shell, '-NoLogo', '-NoProfile', '-NonInteractive', '-Command', preamble + command];
    if (file !== process.execPath || !/^(powershell|pwsh)\.exe$/i.test(basename(shell))
        || JSON.stringify(argv) !== JSON.stringify(exact) || options?.windowsHide !== true || options.shell)
      blocked('unexpected subprocess '+basename(file)+' '+basename(argv[0])+' '+basename(shell)+' '+argv.length);
    note({mode:readFileSync(modePath,'ascii'), started:true});
  }
  return spawn(file, argv, options);
};
for (const name of ['spawnSync','exec','execSync','execFile','execFileSync','fork'])
  cp[name] = () => blocked('unexpected ' + name);
syncBuiltinESMExports();

const loopback = globalThis.fetch;
const rounds = new Map();
let serial = 0;
globalThis.fetch = async (input, init) => {
  const url = new URL(input.url || input);
  if (url.origin === process.env.DEEPSTEAM_PORTAL_ORIGIN)
    return loopback(input, {...init, redirect:'error'});
  if (url.origin !== 'https://api.deepseek.com' || !url.pathname.endsWith('/messages') ||
      new Headers(init.headers).get('x-api-key') !== 'offline-fixture-transport-only')
    blocked('unknown transport');
  const body = JSON.parse(init.body);
  const mode = readFileSync(modePath, 'ascii');
  const index = rounds.get(mode) ?? 0;
  rounds.set(mode,index+1);
  const tools = body.tools.map(t=>t.name);
  if (tools.some(t=>t.startsWith('cua_driver_native__'))) blocked('desktop schema');
  const tail = JSON.stringify(body.messages.at(-1));
  const normalized = tail.replaceAll('\\','');
  const tool = mode === 'computer' ? 'load_harness_tools' : 'pwsh';
  const use = mode !== 'continue' && index < (mode === 'once' ? 2 : 1);
  note({mode,index,tool,offered:tools.includes(tool),result:body.messages.at(-1).content?.some?.(r=>r.type==='tool_result') ?? false,
    computed:/(?:^|\D)378271(?:\D|$)/.test(normalized), denied:/was not approved/.test(normalized),
    unavailable:/"status"\s*:\s*"unavailable"/.test(normalized),
    noDesktopTools:/"tools"\s*:\s*\[\]/.test(normalized)});

  const call = 'permission_' + (++serial);
  const payload = tool === 'pwsh' ? {command,description:'Multiply two synthetic test numbers'} : {capability:'computer'};
  const events = [];
  function event(type,fields) {
    events.push('event: '+type+'\ndata: '+JSON.stringify({type,...fields})+'\n\n');
  }
  event('message_start',{message:{id:'msg_'+call,type:'message',role:'assistant',model:body.model,
    content:[],stop_reason:null,stop_sequence:null,usage:{input_tokens:15,output_tokens:0}}});
  event('content_block_start',{index:0,content_block:use ?
    {type:'tool_use',id:call,name:tool,input:{}} : {type:'text',text:''}});
  event('content_block_delta',{index:0,delta:use ?
    {type:'input_json_delta',partial_json:JSON.stringify(payload)} : {type:'text_delta',text:'Fixture complete.'}});
  event('content_block_stop',{index:0});
  event('message_delta',{delta:{stop_reason:use?'tool_use':'end_turn',stop_sequence:null},usage:{output_tokens:5}});
  event('message_stop',{});
  return new Response(events.join(''), {headers:{'content-type':'text/event-stream'}});
};
