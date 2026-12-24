/** The ledger of the Host with its routes, alone on a port (tests/test_background_work_runner.py). */
import { createServer } from 'node:http';
import { createBackgroundWork } from '../integration/harness/background_work.mjs';
import { backgroundWorkRequest } from '../integration/harness/background_work_http.mjs';
import { modelSeats } from '../integration/harness/model_seats.mjs';
import { relayModelRequest } from '../integration/harness/model_relay.mjs';

const [, , token, directory, port] = process.argv;
const seats = modelSeats();
const ledger = await createBackgroundWork({ directory, seats, tickMs: 100, leaseMs: 3000, send: async () => { throw new Error('unused'); } });
const server = createServer(async (req, res) => {
  const controller = new AbortController();
  res.once('close', () => { if (!res.writableFinished) controller.abort(); });
  const json = (value, status = 200) => { if (!res.destroyed) { res.writeHead(status, { 'Content-Type': 'application/json' }); res.end(JSON.stringify(value)); } };
  if (req.headers.authorization !== 'Bearer ' + token) return json({ error: { code: 'UNAUTHORIZED' } }, 401);
  if (req.url === '/model/v1/relay') return relayModelRequest(req, res, controller.signal, seats);
  try {
    const parts = []; for await (const part of req) parts.push(part);
    const url = new URL(req.url, 'http://host');
    json((await backgroundWorkRequest(ledger, req.method, url.pathname, url.searchParams, JSON.parse(Buffer.concat(parts).toString() || '{}'), controller.signal)).value);
  } catch (error) { json({ error: { code: error.code, message: error.message } }, error.status ?? 500); }
});
server.listen(Number(port), '127.0.0.1', () => console.log(server.address().port));
process.stdin.resume().on('end', () => process.exit(0));
