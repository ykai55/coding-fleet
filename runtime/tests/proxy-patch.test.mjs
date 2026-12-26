import { test } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import http from 'node:http';
import vm from 'node:vm';
import { patchProxy } from '../patch-openchamber.mjs';

const installedPath = '/opt/openchamber/packages/web/build/server/lib/opencode/proxy.js';

test('installed build carries the framing patch and the pin refuses drift', () => {
  const installed = fs.readFileSync(installedPath, 'utf8');
  assert.equal(installed.match(/originalContentLength <= 0 && !req\.headers\?\.\['transfer-encoding'\]/g)?.length, 1);
  assert.match(installed, /proxyReq\.removeHeader\('transfer-encoding'\);\s+proxyReq\.setHeader\('content-length', String\(body\.length\)\);/);
  assert.throws(() => patchProxy(installed), /verification refused/);
});

test('actual replay helper: strict upstream rejects original dual framing and accepts patched UTF-8 body', async t => {
  const installed = fs.readFileSync(installedPath, 'utf8');
  const original = installed.replaceAll("proxyReq.removeHeader('transfer-encoding');", '');
  const serialized = Buffer.from('{"title":"framing-测试"}');
  const received = [];
  const parserErrors = [];
  const upstream = http.createServer((req, res) => {
    const chunks = [];
    req.on('data', chunk => chunks.push(chunk));
    req.on('end', () => {
      received.push({ headers: req.headers, body: Buffer.concat(chunks) });
      res.end('ok');
    });
  });
  upstream.on('clientError', (error, socket) => {
    parserErrors.push(error.code);
    socket.end('HTTP/1.1 400 Bad Request\r\nContent-Length: 0\r\nConnection: close\r\n\r\n');
  });
  await new Promise(resolve => upstream.listen(0, '127.0.0.1', resolve));
  t.after(() => { upstream.closeAllConnections(); upstream.close(); });
  async function replay(source) {
    // Execute the exact installed helper, with the already-parsed body supplied
    // at its serialization boundary. Real ClientRequest and HTTP parser below.
    const expression = source.match(/const replayParsedBody = (\(proxyReq, req\) => \{[\s\S]*?\n\s{4}\});/)[1];
    const helper = vm.runInNewContext(`(${expression})`, { serializeParsedBody: () => serialized });
    return await new Promise((resolve, reject) => {
      const req = http.request({ hostname: '127.0.0.1', port: upstream.address().port, method: 'POST', headers: { 'transfer-encoding': 'chunked', 'content-type': 'application/json' } }, res => {
        res.resume(); res.on('end', () => resolve(res.statusCode));
      });
      req.setTimeout(5000, () => req.destroy(new Error('upstream timeout')));
      req.on('error', reject);
      helper(req, {}); req.end();
    });
  }
  assert.equal(await replay(original), 400);
  assert.ok(parserErrors.some(code => code.startsWith('HPE_')), JSON.stringify(parserErrors));
  assert.equal(await replay(installed), 200);
  assert.equal(received.length, 1);
  assert.equal(received[0].headers['transfer-encoding'], undefined);
  assert.equal(received[0].headers['content-length'], String(serialized.length));
  assert.deepEqual(received[0].body, serialized);
  console.log(`actual helper strict HTTP upstream: original=400 (${parserErrors.join(',')}) patched=200, one framing, byte-exact UTF-8`);
});