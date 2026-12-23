/** One question per line in, the stream of the Host's own model endpoint out (tests/test_host_models.py). */
import { createInterface } from 'node:readline';
import { answerModelRequest, ModelConnections } from '../integration/harness/model_connections.mjs';

const back = process.argv[2];
const connections = new ModelConnections({ retry: { delays: [1, 1] }, limits: { first: 1500, idle: 700 },
  readCalls: async body => {
    const response = await fetch(back, { method: 'POST', body: JSON.stringify(body) });
    if (!response.ok) throw new Error('unavailable');
    return response.json();
  } });
for await (const line of createInterface({ input: process.stdin })) {
  const { plan, body } = JSON.parse(line);
  connections.open('dsexec_test', 'guard', plan);
  let text = '';
  const res = { writeHead() {}, write(part) { text += part; }, end() { this.writableEnded = true; } };
  await answerModelRequest(connections, connections.authorized('dsexec_test', 'guard'), body, res, new AbortController().signal);
  process.stdout.write(JSON.stringify({ text }) + '\n');
}
process.exit(0);
