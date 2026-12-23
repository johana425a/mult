import assert from "node:assert/strict";
import http from "node:http";
import { createRequire } from "node:module";
import type { AddressInfo } from "node:net";
import test from "node:test";

// The compressor of the web server that stands between the page and the API.
const compression = createRequire(__filename)("next/dist/compiled/compression") as () => (
  request: http.IncomingMessage,
  response: http.ServerResponse,
  next: () => void,
) => void;

/** Whether the first line arrives while the response is still being written. */
async function arrivesAtOnce(cacheControl: string): Promise<boolean> {
  const compress = compression();
  const server = http.createServer((request, response) =>
    compress(request, response, () => {
      response.writeHead(200, { "Content-Type": "text/event-stream", "Cache-Control": cacheControl });
      response.write("data: one\n\n");
    }),
  );
  await new Promise<void>(resolve => server.listen(0, "127.0.0.1", resolve));
  const { port } = server.address() as AddressInfo;
  try {
    return await new Promise<boolean>((resolve, reject) => {
      const late = setTimeout(() => resolve(false), 700);
      http.get(
        { host: "127.0.0.1", port, headers: { "Accept-Encoding": "gzip" } },
        response => response.once("data", (chunk: Buffer) => {
          clearTimeout(late);
          resolve(chunk.toString().includes("data: one"));
        }),
      ).on("error", reject);
    });
  } finally {
    server.closeAllConnections();
    await new Promise(resolve => server.close(resolve));
  }
}

test("a stream marked no-transform is not held back by compression", async () => {
  // LiveStreamMiddleware in the API sets this for every live response.
  assert.equal(await arrivesAtOnce("no-cache, no-transform"), true);
  // Without it the line waits: this is why the middleware exists.
  assert.equal(await arrivesAtOnce("no-cache"), false);
});
