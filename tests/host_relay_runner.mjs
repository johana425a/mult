/** The Host's relay on a port of its own (tests/test_host_transport.py). Prints the port, then what it logs. */
import { readFileSync } from 'node:fs';
import { createServer } from 'node:http';
import tls from 'node:tls';
import { trustThisComputer } from '../integration/harness/model_network.mjs';
import { relayModelRequest } from '../integration/harness/model_relay.mjs';
import { modelSeats } from '../integration/harness/model_seats.mjs';

// A computer whose own list holds this certificate, as after installing security software.
const [,, token, trusted] = process.argv;
if (trusted) {
  const lists = tls.getCACertificates;
  tls.getCACertificates = kind => {
    if (kind !== 'system') return lists(kind);
    if (trusted === 'damaged') throw Object.assign(new Error('bad base64 decode'), { code: 'ERR_OSSL_PEM_BAD_BASE64_DECODE' });
    return [readFileSync(trusted, 'utf8')];
  };
  trustThisComputer();
}
const seats = modelSeats();

const server = createServer((req, res) => {
  if (req.headers.authorization !== 'Bearer ' + token || req.url !== '/model/v1/relay') {
    res.writeHead(401, { 'Content-Type': 'application/json' }); res.end('{"error":{"code":"UNAUTHORIZED"}}'); return;
  }
  const controller = new AbortController();
  res.once('close', () => { if (!res.writableFinished) controller.abort(); });
  void relayModelRequest(req, res, controller.signal, seats);
});
server.listen(0, '127.0.0.1', () => console.log(server.address().port));
process.stdin.resume().on('end', () => process.exit(0));
