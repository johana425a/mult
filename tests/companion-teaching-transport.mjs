// Offline SDK transport for companion_teaching_smoke.py. Only loopback is reachable.
import { appendFileSync } from 'node:fs';
import { resolve, relative, isAbsolute } from 'node:path';

const local = globalThis.fetch;
const log = process.env.COMPANION_WIRE_LOG;
if (!log || !process.env.DEEPSTEAM_HARNESS_PROFILE) throw Error('Missing fixture');
for (const file of [log, process.env.DEEPSTEAM_HARNESS_PROFILE]) {
  const path = relative(process.cwd(), resolve(file));
  if (!path || path.startsWith('..') || isAbsolute(path)) throw Error('Unsafe fixture path');
}
let step = 0;
let previous = '';
let source = '';
let report = '';
const evidence = {};
const read = file_path => ['read', {file_path}];
const discover = name => ['surface_tools', {name}];
const teach = (name, args = {}) => ['invoke_surface_tool', {name, arguments:args}];

function next(body, tools) {
  const tail = JSON.stringify(body.messages.at(-1));
  const wire = JSON.stringify(body.messages);
  const manifest = wire + JSON.stringify(body.system);
  const sourceId = manifest.match(/\bnb-[0-9a-f]{8}\b/)?.[0];
  if (!source) source = sourceId ?? '';
  const receipt = {step, previous, source: !!sourceId && sourceId === source,
    history:wire.includes('Report delivered.'), tools,
    error:body.messages.at(-1).content?.some?.(item=>item.is_error) ?? false};
  const require = (ok, expected) => {
    if (!ok) receipt.missing = expected;
  };
  const marker = prefix => tail.match(new RegExp(prefix+'_[a-f0-9]{12}'))?.[0];
  let reply;
  switch (step++) {
    case 0:
      require(receipt.source, 'notebook source locator in active manifest');
      reply = read('study.md');
      break;
    case 1:
      evidence.note = marker('NOTE');
      require(evidence.note, 'workspace note');
      reply = discover('learning_status');
      break;
    case 2:
      require(tail.includes('learning_status'), 'learning_status schema');
      reply = teach('learning_status');
      break;
    case 3:
      evidence.journal = marker('JOURNAL');
      require(evidence.journal, 'recent journal record');
      reply = discover('read_source');
      break;
    case 4:
      require(tail.includes('source_id') && tail.includes('read_source'), 'read_source schema');
      reply = teach('read_source', {source_id:source});
      break;
    case 5:
      evidence.notebook = marker('BOOK');
      require(evidence.notebook, 'notebook text');
      report = [
        '# Revision report', '',
        'To convert metres to centimetres, multiply by 100.',
        'Example from study.md, line 1 — ' + evidence.note,
        'Notebook [' + source + '] — ' + evidence.notebook,
        'Learning journal — ' + evidence.journal,
        'Try 2.4 m in centimetres before checking the answer.', '',
      ].join('\n');
      reply = ['write', {file_path:'review.md', content:report}];
      break;
    case 6:
      reply = read('review.md');
      break;
    case 7:
      require(Object.values(evidence).every(value=>tail.includes(value)), 'read-back before delivery');
      reply = ['present', {files:[{path:'review.md', description:'Revision report'}]}];
      break;
    case 8:
      require(tail.includes('Presented') && tail.includes('review.md'), 'present confirmation');
      reply = ['text', 'Report delivered. See study.md and [' + source + '].'];
      break;
    case 9:
      require(receipt.history && wire.includes('Recheck my report'), 'prior answer and follow-up');
      reply = read('review.md');
      break;
    case 10:
      require(Object.values(evidence).every(value=>tail.includes(value)), 'report on follow-up');
      reply = teach('learning_status');
      break;
    case 11:
      require(tail.includes(evidence.journal), 'journal on follow-up');
      reply = teach('read_source', {source_id:source});
      break;
    case 12:
      require(tail.includes(evidence.notebook), 'earlier notebook reference on follow-up');
      reply = ['text', 'Check complete. 2.4 m equals 240 cm. [' + source + ']'];
      break;
    default:
      receipt.missing = 'no extra model steps';
  }
  if (receipt.error || receipt.missing) reply = ['text','Offline verification failed.'];
  const [name, args] = reply;
  previous = name === 'invoke_surface_tool' ? args.name : name;
  // Retain only the synthetic workflow receipts, never the full prompt or API key.
  appendFileSync(log, JSON.stringify({...receipt, name, action:previous})+'\n');
  return reply;
}

let message = 0;
globalThis.fetch = async (input, init) => {
  const url = new URL(input.url || input);
  if (url.hostname === '127.0.0.1') return local(input, init);
  if (url.hostname !== 'api.deepseek.com' || !url.pathname.endsWith('/messages')
      || new Headers(init.headers).get('x-api-key') !== 'offline-fixture-transport-only') {
    throw Error('Cloud requests are disabled in this test');
  }
  const body = JSON.parse(init.body);
  const tools = (body.tools || []).map(t=>t.name);
  const [name, value] = tools.includes('read') ? next(body, tools) : ['text','Offline study review'];
  const useTool = name !== 'text';
  const id = ++message;
  let stream = '';
  function event(type, fields) {
    stream += 'event: '+type+'\ndata: '+JSON.stringify({type, ...fields})+'\n\n';
  }
  event('message_start', {message:{id:'msg_'+id, role:'assistant', type:'message', model:body.model,
    content:[], stop_reason:null, stop_sequence:null, usage:{input_tokens:13,output_tokens:0}}});
  event('content_block_start', {index:0, content_block:useTool ?
    {type:'tool_use', id:'companion_'+id, name, input:{}} : {type:'text',text:''}});
  event('content_block_delta', {index:0, delta:useTool ?
    {type:'input_json_delta',partial_json:JSON.stringify(value)} : {type:'text_delta',text:value}});
  event('content_block_stop', {index:0});
  event('message_delta', {delta:{stop_reason:useTool?'tool_use':'end_turn',stop_sequence:null},
    usage:{output_tokens:6}});
  event('message_stop', {});
  return new Response(stream, {headers:{'content-type':'text/event-stream'}});
};
