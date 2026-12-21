// Offline transport for the installed official DeepSeek SDK. Never call a cloud endpoint.
import { appendFileSync, readFileSync } from 'node:fs';
const request = globalThis.fetch;
const log = process.env.HARNESS_FIXTURE_LOG;
if (!log || !process.env.DEEPSTEAM_HARNESS_PROFILE) throw new Error('Isolated fixture required');
let count = 0;
let asked = false;
globalThis.fetch = async (input, init) => {
  const url = new URL(input.url || input);
  if (url.hostname === '127.0.0.1') return request(input, init);
  if (url.hostname !== 'api.deepseek.com' || !url.pathname.endsWith('/messages'))
    throw new Error('External network disabled in this test');
  const body = JSON.parse(init.body);
  const tools = (body.tools || []).map(t => t.name);
  const current = JSON.stringify(body.messages.at(-1));
  const headers = new Headers(init.headers);
  if (headers.get('x-api-key') !== 'offline-fixture-transport-only') throw Error('Wrong credential');
  const mode = readFileSync(process.env.HARNESS_FIXTURE_MODE, 'utf8').trim();
  const hasResult = current.includes('FIXTURE_FILE_731');
  const ask = mode === 'ask' && !asked;
  if (ask) asked = true;
  const useTool = ask || (mode === 'read' && !hasResult && count === 0) ||
    (mode === 'stopafter' && !hasResult);
  // Record only fixture markers from the actual request, including any context
  // rebuilt after editing a question. Never write full model requests.
  const markers = JSON.stringify(body.messages).match(/Fixture task [a-z]+|Read verified\.|Fixture response\.|Branch replacement\./g) ?? [];
  appendFileSync(log, JSON.stringify({mode, tools, hasResult, model:body.model,
    markers, hasAnswer:current.includes('FIXTURE_ANSWER_731'),
    effort:body.output_config?.effort, thinking:body.thinking?.type}) + '\n');
  count++;
  if (mode === 'stop' || (mode === 'stopafter' && hasResult)) {
    await new Promise((_, reject) => {
      init.signal.throwIfAborted();
      init.signal.addEventListener('abort', () => reject(init.signal.reason), {once:true});
    });
  }
  const reply = hasResult ? 'Read verified.' : mode === 'branch' ? 'Branch replacement.' : 'Fixture response.';
  let stream = '';
  function event(type, value) {
    stream += 'event: ' + type + '\ndata: ' + JSON.stringify({type,...value}) + '\n\n';
  }
  event('message_start', {message:{id:'msg_'+count, role:'assistant', type:'message', model:body.model,
    content:[],stop_reason:null,stop_sequence:null,usage:{input_tokens:13,output_tokens:0}}});
  if (useTool) {
    const payload = ask ? {questions:[{id:'q1',question:'Fixture?'}]} : {file_path:'fixture.txt'};
    const id = ask ? 'tool_ask_1' : mode === 'stopafter' ? 'tool_read_2' : 'tool_read_1';
    event('content_block_start', {index:0,content_block:{type:'tool_use',id,
      name:ask?'ask_user_question':'read',input:{}}});
    event('content_block_delta', {index:0,delta:{type:'input_json_delta',partial_json:JSON.stringify(payload)}});
  } else {
    event('content_block_start', {index:0,content_block:{type:'text',text:''}});
    event('content_block_delta', {index:0,delta:{type:'text_delta',text:reply}});
  }
  event('content_block_stop', {index:0});
  event('message_delta', {delta:{stop_reason:useTool?'tool_use':'end_turn',stop_sequence:null},usage:{output_tokens:6}});
  event('message_stop', {});
  return new Response(stream, {headers:{'content-type':'text/event-stream'}});
};
