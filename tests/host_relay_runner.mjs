/** The Host's relay on a port of its own (tests/test_host_transport.py). Prints the port, then what it logs. */
import { createServer } from 'node:http';
import { relayModelRequest } from '../integration/harness/model_relay.mjs';
import { modelSeats } from '../integration/harness/model_seats.mjs';

const seats = modelSeats();

const server = createServer((req, res) => {
  if (req.headers.authorization !== 'Bearer ' + process.argv[2] || req.url !== '/model/v1/relay') {
    res.writeHead(401, { 'Content-Type': 'application/json' }); res.end('{"error":{"code":"UNAUTHORIZED"}}'); return;
  }
  const controller = new AbortController();
  res.once('close', () => { if (!res.writableFinished) controller.abort(); });
  void relayModelRequest(req, res, controller.signal, seats);
});
server.listen(0, '127.0.0.1', () => console.log(server.address().port));
process.stdin.resume().on('end', () => process.exit(0));
